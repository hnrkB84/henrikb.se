"""
Inför-inlägg: ett inlägg i data/posts.json inför varje HV71-match.

- Skapas direkt efter HV71:s förra match (första körningen när matchen är nästa på tur).
- Samma match har alltid samma id, så det blir aldrig två inlägg.
- Spelar motståndaren en match emellan skrivs inlägget om med de nya siffrorna och en
  rad om att det uppdaterats. När matchen har startat ändras inlägget inte mer.
- Texten byggs av mallar och siffror (ingen AI), i samma enkla textformat som adminsidan.
"""
import datetime as dt
import hashlib
import json
import math
import os

from gr import GR, fav_level

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo('Europe/Stockholm')
except Exception:  # noqa: BLE001
    TZ = dt.timezone(dt.timedelta(hours=1))

DAYS = ['måndag', 'tisdag', 'onsdag', 'torsdag', 'fredag', 'lördag', 'söndag']
MONTHS = ['januari', 'februari', 'mars', 'april', 'maj', 'juni', 'juli', 'augusti',
          'september', 'oktober', 'november', 'december']
SITE = 'https://henrikb.se/hv71/'
PUBLISH_HOUR = 7    # nya inför-genomgångar släpps tidigast kl. 07 dagen efter HV71:s match
FORMAT = 6          # ändras när inläggets upplägg ändras, så att befintliga inför-inlägg skrivs om
FORM_N = 5          # "spelarna i form" och "ändrad istid": de senaste så här många matcherna
TOI_MIN_DIFF = GR['istid_andring']   # ändrad istid: minst så här många sekunder per match (hv71/granser.js), plus slumptest som spelarsidan
Z90 = 1.645


def sv(v, d=1):
    if v is None:
        return '–'
    s = f'{v:.{d}f}'.replace('.', ',').replace('-', '−')
    return s


def sg(v, d=1):
    if v is None:
        return '–'
    return ('+' if v > 0 else '') + sv(v, d)


def gen(name):
    if name[-1:].isdigit() or name.isupper():
        return name + ':s'
    return name if name[-1:].lower() in 'sxz' else name + 's'


def ordn(n):
    return f'{n}:{"a" if n in (1, 2) else "e"}'


def when(iso):
    t = dt.datetime.fromisoformat(iso.replace('Z', '+00:00')).astimezone(TZ)
    return f'{DAYS[t.weekday()]} {t.day} {MONTHS[t.month - 1]} kl. {t.hour:02d}.{t.minute:02d}', t


def day(date):
    y, m, d = date.split('-')
    return f'{int(d)} {MONTHS[int(m) - 1]}'


def rank(table, key, uuid, higher=True):
    rows = [r for r in table if r.get(key) is not None]
    rows.sort(key=lambda r: r[key], reverse=higher)
    for i, r in enumerate(rows, 1):
        if r['uuid'] == uuid:
            return i
    return None


def form(games, n=10):
    last = games[-n:]
    if not last:
        return None
    f = sum(g['xgf5'] for g in last)
    a = sum(g['xga5'] for g in last)
    return {'n': len(last), 'w': sum(1 for g in last if g['won']),
            'xgp': 100 * f / (f + a) if f + a else None}


def res_text(g, hv_home):
    """Resultat sett från HV71, t.ex. '4–3 efter övertid'."""
    tail = ' efter straffar' if g['so'] else ' efter övertid' if g['ot'] else ''
    return f"{g['gf']}–{g['ga']}{tail}"


# ----------------------------------------------------------------- nytt i FORMAT 4

def quality(table, tg):
    """Skottkvalitet per lag: oblockerade skott (inte straff, inte tom kasse), deras xG och mål. Framåt och bakåt."""
    out = {}
    for r in table:
        gs = [g for g in tg.get(r['uuid'], []) if g.get('qf')]
        if not gs:
            continue
        f = [sum(g['qf'][i] for g in gs) for i in range(3)]
        a = [sum(g['qa'][i] for g in gs) for i in range(3)]
        out[r['uuid']] = {'gp': len(gs), 'n': f[0] / len(gs), 'x': 100 * f[1] / f[0] if f[0] else None,
                          'g': 100 * f[2] / f[0] if f[0] else None, 'na': a[0] / len(gs),
                          'xa': 100 * a[1] / a[0] if a[0] else None, 'ga': 100 * a[2] / a[0] if a[0] else None,
                          'tot': f, 'tota': a}
    return out


def rank_in(d, uuid, key, higher):
    vals = sorted((v[key] for v in d.values() if v.get(key) is not None), reverse=higher)
    v = (d.get(uuid) or {}).get(key)
    if v is None:
        return None
    return 1 + sum(1 for x in vals if (x > v if higher else x < v))


def mean_of(d, key, w=None):
    rows = [v for v in d.values() if v.get(key) is not None]
    return sum(v[key] for v in rows) / len(rows) if rows else None


def q_rows(Q, hv, opp):
    """Rader i samma form som 'Lagen mot varandra'."""
    spec = [('n', 'Skott per match', 'Skott som inte blockerats, även de som missar målet. Straffar och skott mot tom kasse räknas inte.', True, 1, ''),
            ('x', 'Borde gå in (enligt modellen)', 'Hur ofta skotten brukar bli mål från de platser laget skjuter från. Högre = bättre lägen.', True, 2, ' %'),
            ('g', 'Gick in', 'Hur ofta skotten faktiskt blivit mål.', True, 2, ' %'),
            ('na', 'Skott emot per match', 'Samma sak åt andra hållet: motståndarnas skott.', False, 1, ''),
            ('xa', 'Motståndarnas skott borde gå in', 'Lägre = laget släpper till sämre lägen.', False, 2, ' %'),
            ('ga', 'Motståndarnas skott gick in', 'Lägre = färre av skotten emot har blivit mål. Här syns målvakterna.', False, 2, ' %')]
    rows = []
    for k, lbl, ex, hi, d_, unit in spec:
        a, b = Q[hv].get(k), Q[opp].get(k)
        rows.append({'label': lbl, 'ex': ex, 'hv': None if a is None else round(a, d_), 'opp': None if b is None else round(b, d_),
                     'unit': unit, 'dec': d_, 'higher': hi, 'mean': round(mean_of(Q, k), d_), 'thr': GR['skottkval'] if unit else GR['skott'],
                     'rank': [rank_in(Q, hv, k, hi), rank_in(Q, opp, k, hi)]})
    return rows


def player_games(ctx, team, games):
    """Spelarstatistik (SHL:s egen, per match) för lagets matcher, ur cachen som spelarsidan sparar."""
    cdir = os.path.join(ctx['root'], 'data', 'hv71', 'cache', str(ctx['season_code']), 'spelare')
    out = []
    for g in games:
        try:
            with open(os.path.join(cdir, g['g'] + '.json'), encoding='utf-8') as f:
                d = json.load(f)
        except Exception:  # noqa: BLE001  (saknas matchen hoppas den över)
            continue
        rows = (d.get('sk') or {}).get('h' if g['home'] else 'a') or []
        if rows:
            out.append(rows)
    return out


def hot_players(ctx, team, n_show=3):
    """De som gjort mest poäng de senaste FORM_N matcherna, jämfört med säsongen."""
    games = ctx['team_games'][team]
    allg = player_games(ctx, team, games)
    last = player_games(ctx, team, games[-FORM_N:])
    if len(last) < FORM_N:
        return None
    season, recent = {}, {}
    for store, gl in ((season, allg), (recent, last)):
        for rows in gl:
            for r in rows:
                p = store.setdefault(r['pid'], {'name': r['name'], 'nr': r.get('nr'), 'pos': r.get('pos'), 'gp': 0, 'g': 0, 'a': 0, 'sog': 0})
                p['gp'] += 1
                for k in ('g', 'a', 'sog'):
                    p[k] += r.get(k) or 0
    top = sorted(recent.items(), key=lambda kv: (-(kv[1]['g'] + kv[1]['a']), -kv[1]['g'], -kv[1]['sog'], kv[1]['name']))
    res = []
    for pid, p in top[:n_show]:
        if p['g'] + p['a'] == 0:
            break
        s_ = season.get(pid, p)
        res.append({'name': p['name'], 'nr': p['nr'], 'pos': p['pos'], 'gp': p['gp'], 'g': p['g'], 'a': p['a'], 'p': p['g'] + p['a'],
                    'sog': p['sog'], 'season_gp': s_['gp'], 'season_p': s_['g'] + s_['a'],
                    'season_ppg': round((s_['g'] + s_['a']) / s_['gp'], 2) if s_['gp'] else None})
    return {'n': len(last), 'players': res}


def toi_change(ctx, team, n_show=3):
    """Vem har fått klart mer eller mindre istid de senaste FORM_N matcherna än tidigare under säsongen."""
    games = ctx['team_games'][team]
    if len(games) < FORM_N + 5:
        return None
    before = player_games(ctx, team, games[:-FORM_N])
    last = player_games(ctx, team, games[-FORM_N:])
    if len(last) < FORM_N:
        return None
    agg = {}
    for key, gl in (('b', before), ('l', last)):
        for rows in gl:
            for r in rows:
                if not r.get('toi'):
                    continue
                p = agg.setdefault(r['pid'], {'name': r['name'], 'nr': r.get('nr'), 'pos': r.get('pos'), 'b': [], 'l': []})
                p[key].append(r['toi'])
    ch = []
    for p in agg.values():
        if len(p['b']) < GR['form_andel'] * len(before) or len(p['l']) < FORM_N - GR['form_miss']:   # ordinarie (samma regel som spelarsidan)
            continue
        b, l_ = sum(p['b']) / len(p['b']), sum(p['l']) / len(p['l'])
        var = lambda a, m: sum((x - m) ** 2 for x in a) / max(1, len(a) - 1)  # noqa: E731
        se = math.sqrt(var(p['l'], l_) / len(p['l']) + var(p['b'], b) / len(p['b']))
        if abs(l_ - b) >= TOI_MIN_DIFF and abs(l_ - b) - Z90 * se > 0:   # samma som spelarsidan: minst gränsen och större än slumpen
            ch.append({'name': p['name'], 'nr': p['nr'], 'pos': p['pos'], 'before': round(b), 'last': round(l_),
                       'diff': round(l_ - b), 'gp_before': len(p['b']), 'gp_last': len(p['l'])})
    up = sorted([c for c in ch if c['diff'] > 0], key=lambda c: -c['diff'])[:n_show]
    down = sorted([c for c in ch if c['diff'] < 0], key=lambda c: c['diff'])[:n_show]
    return {'n': len(last), 'n_before': len(before), 'up': up, 'down': down}


def season_cat(ctx, cat, n_games):
    """SHL:s egen säsongsstatistik (samma som shl.se/statistik), en rad per lag, nyckel = lagkod."""
    get = ctx['get']
    ssgt = (get('/sports-v2/season-series-game-types-filter') or {}).get('ssgtUuid')
    d = get('/statistics-v2/stats-info/' + cat, {'ssgtUuid': ssgt, 'count': 100})
    rows = (d or [{}])[0].get('stats', [])
    out = {}
    for x in rows:
        code = (x.get('info') or {}).get('teamCode') or (x.get('info') or {}).get('code')
        if code:
            out[code] = x
    if not out or max(int(x.get('GP') or 0) for x in out.values()) > n_games + 1:
        raise ValueError(f'{cat}: verkar gälla en annan säsong')
    return out


def faceoffs(ctx, table, hv, opp, log):
    try:
        raw = season_cat(ctx, 'teams_faceoff', max(r['gp'] for r in table))
    except Exception as e:  # noqa: BLE001
        log('Inför: tekningar saknas:', e)
        return None
    by = {}
    for r in table:
        x = raw.get(r.get('code'))
        if not x:
            continue
        fo, fow = int(x.get('FO') or 0), int(x.get('FOW') or 0)
        o, ow = int(x.get('OFO') or 0), int(x.get('OFOW') or 0)
        dz, dw = int(x.get('DFO') or 0), int(x.get('DFOW') or 0)
        n, nw = fo - o - dz, fow - ow - dw
        by[r['uuid']] = {'tot': 100 * fow / fo if fo else None, 'o': 100 * ow / o if o else None,
                         'n': 100 * nw / n if n > 0 else None, 'd': 100 * dw / dz if dz else None,
                         'cnt': [fo, o, n, dz], 'won': [fow, ow, nw, dw]}
    if hv not in by or opp not in by:
        return None
    rows = []
    for k, lbl, ex in (('tot', 'Alla tekningar', 'Andel vunna tekningar i hela matchen.'),
                       ('o', 'I anfallszon', 'Tekningar vid motståndarnas mål. Vinns den blir det ofta ett skott direkt.'),
                       ('n', 'I mittzon', 'Tekningar vid mittcirkeln och de två punkterna i mittzonen.'),
                       ('d', 'I försvarszon', 'Tekningar vid eget mål. Förloras den får motståndarna pucken nära mål.')):
        tot_w = sum(v['won'][('tot', 'o', 'n', 'd').index(k)] for v in by.values())
        tot_c = sum(v['cnt'][('tot', 'o', 'n', 'd').index(k)] for v in by.values())
        a, b = by[hv][k], by[opp][k]
        rows.append({'label': lbl, 'ex': ex, 'hv': None if a is None else round(a, 1), 'opp': None if b is None else round(b, 1),
                     'unit': ' %', 'dec': 1, 'higher': True, 'mean': round(100 * tot_w / tot_c, 1) if tot_c else None, 'thr': GR['tekning'],
                     'rank': [rank_in(by, hv, k, True), rank_in(by, opp, k, True)],
                     'n': [by[hv]['cnt'][('tot', 'o', 'n', 'd').index(k)], by[opp]['cnt'][('tot', 'o', 'n', 'd').index(k)]]})
    return rows


def penalties(ctx, table, hv, opp, log):
    try:
        raw = season_cat(ctx, 'teams_penalty', max(r['gp'] for r in table))
    except Exception as e:  # noqa: BLE001
        log('Inför: utvisningar saknas:', e)
        return None
    by = {}
    for r in table:
        x = raw.get(r.get('code'))
        if not x or not int(x.get('GP') or 0):
            continue
        gp = int(x['GP'])
        by[r['uuid']] = {'pen': (int(x.get('Minor') or 0) + int(x.get('Major') or 0)) / gp, 'pim': int(x.get('PIM') or 0) / gp}
    if hv not in by or opp not in by:
        return None
    rows = []
    for k, lbl, ex, d_ in (('pen', 'Utvisningar per match', 'Två- och femminutersutvisningar som laget dragit på sig. Varje sådan ger motståndarna powerplay.', 2),
                           ('pim', 'Utvisningsminuter per match', 'Alla utvisningsminuter, även tiominuters och matchstraff som inte ger powerplay.', 1)):
        rows.append({'label': lbl, 'ex': ex, 'hv': round(by[hv][k], d_), 'opp': round(by[opp][k], d_), 'unit': '', 'dec': d_,
                     'thr': GR['utv'] if k == 'pen' else GR['utvmin'],
                     'higher': False, 'mean': round(mean_of(by, k), d_),
                     'rank': [rank_in(by, hv, k, False), rank_in(by, opp, k, False)]})
    return rows


def compute(out, ctx, up, log=print):
    """Allt som inför-sidan (hv71/infor/) visar, som data. Samma siffror som inlägget."""
    table = out['table']
    hv, opp = ctx['hv'], up['opp_uuid']
    H = next(r for r in table if r['uuid'] == hv)
    O = next(r for r in table if r['uuid'] == opp)
    on = O['name']
    when_txt, _ = when(up['iso'])
    tg = ctx['team_games']
    gk_all = {r['uuid']: sum(g['xga'] - g['ga'] for g in ctx['goalies'].get(r['uuid'], {}).values()) for r in table}
    for r in table:
        r['_ppg'] = r['pts'] / r['gp'] if r['gp'] else None
        r['_gk'] = gk_all[r['uuid']]
    # Powerplay/boxplay: ligans alla mål delat med alla lägen (samma snitt som på skottsidan), övrigt snittet av lagen
    spc = {k: v for k, v in (out.get('special') or {}).items() if k in ('ppp', 'pkp') and v is not None}
    mean = lambda k: spc[k] if k in spc else sum(r[k] for r in table if r.get(k) is not None) / max(1, sum(1 for r in table if r.get(k) is not None))  # noqa: E731

    def team(r, t):
        f = form(tg[t])
        seq = [('V' if g['won'] else 'F') + ('Ö' if g['ot'] else 'S' if g['so'] else '') for g in tg[t][-10:]]
        st = ctx['starters'].get(t)
        gk = None
        if st:
            gl = next((g for g in ctx['goalies'][t].values() if g['name'] == st['name']), None)
            gk = {'name': st['name'], 'svp': round(100 * (gl['sa'] - gl['ga']) / gl['sa'], 1) if gl and gl['sa'] else None,
                  'gsax': round(gl['xga'] - gl['ga'], 1) if gl and gl['sa'] else None, 'gp': len(gl['games']) if gl else None}
        top = sorted(ctx['players'][t].items(), key=lambda x: -x[1]['ixg'])[:3]
        NET = ctx.get('net') or {}
        netof = lambda key, pid: {k: NET[key][pid][k] for k in ('n', 'x')} if pid in NET.get(key, {}) else None  # noqa: E731
        gk_items = [(pid, g) for pid, g in ctx['goalies'][t].items() if g['sa']]
        gks = [g for _, g in gk_items]
        is_last = lambda pid, g: bool(st) and (pid == st.get('pid') if st.get('pid') else g['name'] == st['name'])  # noqa: E731
        goalies = sorted([{'name': g['name'], 'gp': len(g['games']), 'svp': round(100 * (g['sa'] - g['ga']) / g['sa'], 1),
                           'gsax': round(g['xga'] - g['ga'], 1), 'last': is_last(pid, g),
                           'gsax5': round(g['st']['5v5'][1] - g['st']['5v5'][0], 1) if '5v5' in g.get('st', {}) else None,
                           'gsaxbp': round(g['st']['bp'][1] - g['st']['bp'][0], 1) if 'bp' in g.get('st', {}) else None,
                           'net': netof('gk', pid)}
                          for pid, g in gk_items],
                         key=lambda x: (-x['gp'], x['name']))
        sa, ga, xga = (sum(g[k] for g in gks) for k in ('sa', 'ga', 'xga'))
        tot = lambda k: round(sum(g['st'][k][1] - g['st'][k][0] for g in gks if k in g.get('st', {})), 1)  # noqa: E731
        gk_total = {'svp': round(100 * (sa - ga) / sa, 1), 'gsax': round(xga - ga, 1), 'gsax5': tot('5v5'), 'gsaxbp': tot('bp')} if sa else None
        return {'goalies': goalies, 'gk_total': gk_total, 'name': 'HV71' if t == hv else r['name'], 'pos': r['pos'], 'pts': r['pts'], 'gp': r['gp'],
                'form': {'n': f['n'], 'w': f['w'], 'xgp': None if f['xgp'] is None else round(f['xgp'], 1), 'seq': seq} if f else None,
                'goalie': gk, 'shooters': [{'name': x['name'], 'g': x['g'], 'ixg': round(x['ixg'], 1), 'net': netof('sh', pid)} for pid, x in top]}

    # Raderna i "Lagen mot varandra": [nyckel, rubrik, förklaring, högre är bättre, decimaler, enhet]
    spec = [('_ppg', 'Poäng per match', 'Tre för vinst, två för vinst efter övertid eller straffar, en för förlust efter övertid eller straffar.', True, 2, ''),
            ('xgfp5', 'Andel av chanserna 5 mot 5', 'Hur stor del av chanserna (xG) laget har när lagen är fulltaliga. 50 % är jämnt.', True, 1, ' %'),
            ('cfp5', 'Andel av skottförsöken 5 mot 5', 'Alla skott, även blockerade och utanför. Visar vem som har pucken mest.', True, 1, ' %'),
            ('ppp', 'Powerplay', 'Andel powerplay som blir mål.', True, 1, ' %'),
            ('pkp', 'Boxplay', 'Andel boxplay utan insläppt mål.', True, 1, ' %'),
            ('_gk', 'Målvakterna mot förväntat', 'Insläppta mål jämfört med vad skotten brukar ge. Plus = räddat mer än förväntat.', True, 1, ' mål'),
            ('pdo5', 'PDO', 'Lagets räddnings- plus skyttprocent 5 mot 5. Snittet är 100. Långt från 100 beror ofta delvis på tur, men kan också spegla avslut och målvaktsspel.', None, 1, '')]
    ROW_THR = {'_ppg': GR['ppg'], 'xgfp5': GR['andel_klart'], 'cfp5': GR['andel_klart'], 'ppp': GR['pp'], 'pkp': GR['pk'], '_gk': GR['gk_lag']}
    rows = []
    for k, lbl, ex, hi, d_, unit in spec:
        a, b = H.get(k), O.get(k)
        rows.append({'label': lbl, 'ex': ex, 'hv': None if a is None else round(a, d_), 'opp': None if b is None else round(b, d_),
                     'unit': unit, 'dec': d_, 'higher': hi, 'mean': round(mean(k), d_), 'thr': ROW_THR.get(k),
                     'rank': [rank(table, k, hv, hi is not False), rank(table, k, opp, hi is not False)] if hi is not None else None})
    h2h = [{'date': g['date'], 'home': g['home'], 'won': g['won'], 'res': res_text(g, g['home']),
            'xgf': round(g['xgf'], 1), 'xga': round(g['xga'], 1)} for g in tg[hv] if g['opp'] == opp]
    fh, fo = form(tg[hv]), form(tg[opp])
    extra = {}
    for key, fn in (('quality', lambda: q_rows(quality(table, tg), hv, opp)),
                    ('hot', lambda: [hot_players(ctx, hv), hot_players(ctx, opp)]),
                    ('toi', lambda: toi_change(ctx, hv)),
                    ('faceoffs', lambda: faceoffs(ctx, table, hv, opp, log)),
                    ('penalties', lambda: penalties(ctx, table, hv, opp, log))):
        try:                      # en del som strular ska inte stoppa resten av genomgången
            extra[key] = fn()
        except Exception as e:  # noqa: BLE001
            log(f'Inför: {key} kunde inte räknas:', type(e).__name__, e)
            extra[key] = None
    return {**extra, 'game': up['uuid'], 'home': up['home'], 'opp': on, 'iso': up['iso'], 'when': when_txt,
            'p_win': round(up['p_win'], 3), 'p_ot': round(up['p_ot'], 3), 'xg': [round(up['xg_hv'], 2), round(up['xg_opp'], 2)],
            'teams': [team(H, hv), team(O, opp)], 'rows': rows, 'h2h': h2h,
            'net_league': (ctx.get('net') or {}).get('league'),
            'keys': keys_text(H, O, on, gk_all[hv], gk_all[opp], fh, fo, mean, extra), 'read': read_text(up['p_win'], on),
            'updated': dt.datetime.now(dt.timezone.utc).isoformat(timespec='minutes')}


def _lvl(v, m, t):
    """1 = klart över snittet, -1 = klart under, 0 = nära snittet (eller saknas)."""
    if v is None or m is None:
        return 0
    return 1 if v - m >= t else -1 if v - m <= -t else 0


def _near(v, m):
    """Neutral text under gränsen: åt vilket håll, utan värdeord."""
    return 'ligger strax över snittet' if v > m else 'ligger strax under snittet' if v < m else 'ligger på snittet'


def keys_text(H, O, on, gk_hv, gk_opp, fh, fo, mean, extra=None):
    """'Var matchen avgörs'. Reglerna i hv71/granser.js: varje påstående prövas för sig mot SHL-snittet,
    samma gränser åt båda hållen, neutral text under gränsen, inga spådomar."""
    hn = 'HV71'
    keys = []
    pc = ' %'

    # Andel av chanserna 5 mot 5 (50 % är jämnt)
    a_, b_ = H['xgfp5'], O['xgfp5']
    if None not in (a_, b_) and abs(a_ - b_) >= GR['andel_klart']:
        bn, bv, wn, wv = (hn, a_, on, b_) if a_ > b_ else (on, b_, hn, a_)
        if bv - 50 >= GR['andel_jamnt']:
            t = f'{bn} har klart större del av chanserna 5 mot 5 än {wn} ({sv(bv)}{pc} mot {sv(wv)}{pc}, 50{pc} är jämnt).'
            if bn == hn and a_ - 50 >= GR['andel_klart']:
                t += ' HV71 har övertaget i spelet.'
            elif bn == on and a_ < 50:
                t += ' HV71 behöver hålla undan framför eget mål.'
            keys.append((abs(a_ - b_), t))

    # Powerplay mot boxplay: varje lags siffra prövas för sig mot SHL-snittet
    mpp, mpk = mean('ppp'), mean('pkp')

    def special(att, pp, dfn, pk):
        la, ld = _lvl(pp, mpp, GR['pp']), _lvl(pk, mpk, GR['pk'])
        if la == 0 and ld == 0:
            return
        pa = (f'{gen(att)} powerplay är starkt ({sv(pp)}{pc}, snittet är {sv(mpp)}{pc})' if la > 0 else
              f'{gen(att)} powerplay har haft det tungt ({sv(pp)}{pc}, snittet är {sv(mpp)}{pc})' if la < 0 else
              f'{gen(att)} powerplay {_near(pp, mpp)} ({sv(pp)}{pc})')
        pd = (f'{gen(dfn)} boxplay är starkt ({sv(pk)}{pc}, snittet är {sv(mpk)}{pc})' if ld > 0 else
              f'{gen(dfn)} boxplay släpper in mycket ({sv(pk)}{pc}, snittet är {sv(mpk)}{pc})' if ld < 0 else
              f'{gen(dfn)} boxplay {_near(pk, mpk)} ({sv(pk)}{pc})')
        fav = la - ld                       # > 0 talar för powerplaylaget
        join = ' men ' if la * -ld < 0 else ' och '
        t = pa + join + pd + '.'
        if att == hn:
            t += f' Utvisningar på {on} kan bli dyra.' if fav > 0 and la >= 0 else ' Det talar emot powerplaymål för HV71.' if fav < 0 and la <= 0 else ''
        else:
            t += ' Disciplin blir viktigt.' if fav > 0 and la >= 0 else ' Utvisningar på HV71 är inte det farligaste i den här matchen.' if fav < 0 and la <= 0 else ''
        keys.append((abs(pp - mpp) * (la != 0) + abs(pk - mpk) * (ld != 0), t))

    if None not in (H['ppp'], O['pkp']):
        special(hn, H['ppp'], on, O['pkp'])
    if None not in (O['ppp'], H['pkp']):
        special(on, O['ppp'], hn, H['pkp'])

    # Målvakterna: varje lag för sig mot förväntat (0)
    gk = [(n, v) for n, v in ((hn, gk_hv), (on, gk_opp)) if v is not None and abs(v) >= GR['gk_lag']]
    if gk:
        word = lambda v: 'färre' if v > 0 else 'fler'  # noqa: E731
        if len(gk) == 2 and (gk[0][1] > 0) == (gk[1][1] > 0):
            t = (f'Båda lagens målvakter har släppt in klart {word(gk[0][1])} mål än förväntat '
                 f'({gen(hn)} {sv(abs(gk[0][1]))}, {gen(on)} {sv(abs(gk[1][1]))}), räknat på skotten de mött.')
        else:
            t = 'Målvakterna: ' + ' och '.join(f'{gen(n)} har släppt in {sv(abs(v))} mål {word(v)} än förväntat' for n, v in gk) + ', räknat på skotten de mött.'
        keys.append((max(abs(v) for _, v in gk), t))

    # PDO: båda lagen, båda hållen
    for n, T in ((hn, H), (on, O)):
        p = T['pdo5']
        if p is None:
            continue
        if p <= 100 - GR['pdo_lag']:
            keys.append((2 * (100 - p), f'{n} har gjort färre mål och släppt in fler än chanserna säger (PDO {sv(p)}, snittet är 100). Det kan vara otur, men också svaga avslut eller svagt målvaktsspel.'))
        elif p >= 100 + GR['pdo_lag']:
            keys.append((2 * (p - 100), f'{n} har gjort fler mål och släppt in färre än chanserna säger (PDO {sv(p)}, snittet är 100). Det kan vara tur, men också skickliga avslut eller bra målvaktsspel.'))

    # Formen: båda lagen, senaste matcherna mot säsongen
    for n, f, T in ((hn, fh, H), (on, fo, O)):
        if f and f['xgp'] is not None and T['xgfp5'] is not None and abs(f['xgp'] - T['xgfp5']) >= GR['form']:
            up_ = f['xgp'] > T['xgfp5']
            keys.append((abs(f['xgp'] - T['xgfp5']), f'{n} har skapat {"mer" if up_ else "mindre"} än under säsongen i stort: {sv(f["xgp"])}{pc} av chanserna 5 mot 5 de senaste {f["n"]} matcherna, mot {sv(T["xgfp5"])}{pc} hela säsongen.'))

    extra = extra or {}
    # Skottkvaliteten: anfall mot motståndarens försvar, båda prövade mot SHL-snittet
    q = {r['label']: r for r in (extra.get('quality') or [])}
    qo, qd = q.get('Borde gå in (enligt modellen)'), q.get('Motståndarnas skott borde gå in')
    if qo and qd:
        for att, dfn, ka, kd in ((hn, on, 'hv', 'opp'), (on, hn, 'opp', 'hv')):
            ov, dv = qo[ka], qd[kd]
            lo, ld = _lvl(ov, qo['mean'], GR['skottkval']), _lvl(dv, qd['mean'], GR['skottkval'])
            if lo == 0 and ld == 0:
                continue
            pa = (f'{att} kommer till klart bättre lägen än snittet (skotten borde gå in {sv(ov, 2)}{pc}, snittet är {sv(qo["mean"], 2)}{pc})' if lo > 0 else
                  f'{att} kommer till klart sämre lägen än snittet (skotten borde gå in {sv(ov, 2)}{pc}, snittet är {sv(qo["mean"], 2)}{pc})' if lo < 0 else
                  f'{gen(att)} skottlägen {_near(ov, qo["mean"])} ({sv(ov, 2)}{pc})')
            pd = (f'{dfn} släpper till klart farligare lägen än snittet ({sv(dv, 2)}{pc})' if ld > 0 else
                  f'{dfn} släpper till klart ofarligare lägen än snittet ({sv(dv, 2)}{pc})' if ld < 0 else
                  f'lägena {dfn} släpper till {_near(dv, qd["mean"])} ({sv(dv, 2)}{pc})')
            join = ' men ' if lo * ld < 0 else ' och '
            keys.append((4 * (abs(ov - qo['mean']) * (lo != 0) + abs(dv - qd['mean']) * (ld != 0)), f'{pa}{join}{pd}.'))

    # Tekningar: varje lag mot SHL-snittet
    fo_rows = extra.get('faceoffs') or []
    if fo_rows and fo_rows[0]['mean'] is not None:
        r0, parts, sc = fo_rows[0], [], 0
        for n, k in ((hn, 'hv'), (on, 'opp')):
            lv = _lvl(r0[k], r0['mean'], GR['tekning'])
            if lv:
                parts.append(f'{n} vinner klart {"fler" if lv > 0 else "färre"} tekningar än snittet ({sv(r0[k])}{pc})')
                sc = max(sc, abs(r0[k] - r0['mean']))
        if parts:
            keys.append((sc, ' och '.join(parts) + f'. Snittet i SHL är {sv(r0["mean"])}{pc}.'))

    # Utvisningar: båda lagen, båda hållen
    pen = (extra.get('penalties') or [None])[0]
    if pen and pen['mean']:
        for n, k in ((on, 'opp'), (hn, 'hv')):
            d = pen[k] - pen['mean']
            if d >= GR['utv']:
                keys.append((4 * d, f'{n} drar på sig många utvisningar ({sv(pen[k], 1)} per match, snittet är {sv(pen["mean"], 1)}).'
                             + (' HV71:s powerplay kan få många lägen.' if n == on else ' Disciplinen kan avgöra.')))
            elif d <= -GR['utv']:
                keys.append((4 * -d, f'{n} drar på sig få utvisningar ({sv(pen[k], 1)} per match, snittet är {sv(pen["mean"], 1)}).'))

    hot = (extra.get('hot') or [None, None])[1]
    if hot and hot['players'] and hot['players'][0]['p'] >= 6:
        h = hot['players'][0]
        keys.append((h['p'], f'Håll koll på {h["name"]} i {on}: {h["p"]} poäng ({h["g"]} mål, {h["a"]} assist) de senaste {hot["n"]} matcherna.'))
    keys.sort(key=lambda k: -k[0])
    out = [t for _, t in keys[:4]] or ['Inga av siffrorna skiljer sig klart från SHL-snittet eller mellan lagen.']
    return [t.replace(' %', '\u00a0%') for t in out]


def read_text(p, on):
    k = ['noll', 'en', 'två', 'tre', 'fyra', 'fem', 'sex', 'sju', 'åtta', 'nio', 'tio'][int(p * 10 + 0.5)]
    lv = fav_level(p)
    if lv == 2:
        return f'HV71 är klar favorit och vinner ungefär {k} av tio sådana matcher, men i hockey kan ett enda mål vända allt.'
    if lv == 1:
        return f'HV71 är favorit och vinner ungefär {k} av tio sådana matcher, men i hockey kan ett enda mål vända allt.'
    if lv == 0:
        return f'Det här är jämnt på papperet. HV71 vinner ungefär {k} av tio sådana matcher, så dagsformen avgör.'
    if lv == -1:
        return f'{on} är favorit, men HV71 vinner ändå ungefär {k} av tio sådana matcher. Det är långt ifrån avgjort.'
    return f'HV71 är klar underdog och vinner ungefär {k} av tio sådana matcher. Poäng här vore en bonus.'


def build_text(data, note):
    """Det korta inför-inlägget. Allt annat finns på inför-sidan."""
    on, p = data['opp'], data['p_win']
    L = []
    if note:
        L += [f'*{note}*', '']
    if fav_level(p) > 0:
        fav = f'HV71 är favorit och vinner i {round(p * 100)} % av fallen enligt modellen.'
    elif fav_level(p) < 0:
        fav = f'{on} är favorit: HV71 vinner i {round(p * 100)} % av fallen enligt modellen.'
    else:
        fav = f'Det är jämnt: HV71 vinner i {round(p * 100)} % av fallen enligt modellen.'
    where = f'HV71 tar emot {on}' if data['home'] else f'HV71 gästar {on}'
    L += [f'{where} {data["when"]}. {fav}', '',
          f'**[Se hela genomgången: lagen mot varandra, spelarna i form, skottkvaliteten, målvakterna och tekningarna →]({SITE}infor/)**', '',
          '## Var matchen avgörs']
    L += [f'- {t}' for t in data['keys']]
    L += ['', data['read'], '',
          f'*Siffrorna är automatiskt framräknade ur SHL:s matchdata. Under matchen: följ den på [Matchen]({SITE}live/).*']
    title = f'Inför HV71–{on}' if data['home'] else f'Inför {on}–HV71'
    return title, '\n'.join(L).replace(' %', '\u00a0%')


def write_infor(path, data, log):
    old = None
    try:
        with open(path, encoding='utf-8') as f:
            old = json.load(f)
    except Exception:  # noqa: BLE001
        pass
    if old and {k: v for k, v in old.items() if k != 'updated'} == {k: v for k, v in data.items() if k != 'updated'}:
        return
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)
    log('Inför: skrev infor.json')


def digest(text):
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]


def run(out, ctx, posts_path, log=print):
    ups = out['hv'].get('upcoming') or []
    if not ups:
        log('Inför: ingen kommande HV71-match')
        return
    up = ups[0]
    infor_path = os.path.join(os.path.dirname(posts_path), 'hv71', 'infor.json')
    pid = 'hv71-infor-' + up['uuid']
    sig = [len(ctx['team_games'][ctx['hv']]), len(ctx['team_games'][up['opp_uuid']])]
    with open(posts_path, encoding='utf-8') as f:
        posts = json.load(f)
    old = next((x for x in posts if x.get('id') == pid), None)
    # Ny genomgång först kl. 07.00 morgonen efter HV71:s senaste match, när hela omgången är spelad.
    played = out['hv'].get('games') or []
    if not old and played:
        last = dt.date.fromisoformat(played[-1]['date'])
        release = dt.datetime.combine(last + dt.timedelta(days=1), dt.time(PUBLISH_HOUR), tzinfo=TZ)
        if dt.datetime.now(TZ) < release:
            write_infor(infor_path, {'pending': True, 'release': release.isoformat(), 'opp': up['opp'], 'home': up['home'],
                                     'updated': dt.datetime.now(dt.timezone.utc).isoformat(timespec='minutes')}, log)
            log(f'Inför: väntar till {release:%d/%m %H.%M} med genomgången inför {up["opp"]}')
            return
    data = compute(out, ctx, up, log)
    write_infor(infor_path, data, log)
    if old:
        auto = old.get('auto') or {}
        if auto.get('hash') != digest(old.get('text', '')):
            log('Inför: inlägget har redigerats för hand, rörs inte')
            return
        if auto.get('sig') == sig and auto.get('v') == FORMAT:
            log('Inför: inlägget finns redan och inget nytt har spelats')
            return
    note = None
    if old and (old.get('auto') or {}).get('sig') != sig:
        last = ctx['team_games'][up['opp_uuid']][-1]
        opp_name = ctx['teams_ref'][up['opp_uuid']]['name']
        vs = ctx['teams_ref'][last['opp']]['name']
        now = dt.datetime.now(TZ)
        note = (f'Uppdaterad {now.day} {MONTHS[now.month - 1]} efter {gen(opp_name)} match mot {vs} '
                f"({last['gf']}–{last['ga']}).")
    title, text = build_text(data, note)
    today = dt.datetime.now(TZ).date().isoformat()
    post = {'id': pid, 'kind': 'inlagg', 'tags': ['HV71'], 'title': title,
            'date': old['date'] if old else today, 'text': text,
            'auto': {'game': up['uuid'], 'sig': sig, 'v': FORMAT, 'hash': digest(text)}}
    posts = [post] + [x for x in posts if x.get('id') != pid]   # nyast först vid samma datum
    posts.sort(key=lambda x: x.get('date', ''), reverse=True)
    tmp = posts_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(json.dumps(posts, ensure_ascii=False, indent=2) + '\n')
    os.replace(tmp, posts_path)
    log(f'Inför: {"uppdaterade" if old else "skapade"} "{title}"')
