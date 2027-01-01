#!/usr/bin/env python3
"""
HV71 i siffror – spelarsidan. Skriver data/hv71/players.json åt henrikb.se/hv71/spelare/.

Anropas av build.py efter att skotten fått sin xG. Bara Pythons standardbibliotek.

Källor per match (sparas i data/hv71/cache/<säsong>/spelare/, hämtas bara en gång):
  - gameday/player-stats/{match}   istid (TOI), tröjnummer, femma, position, tacklingar, blockerade skott, tekningar
  - gameday/play-by-play/{match}   vilka spelare som var på isen vid varje MÅL (pop/nep)
Hämtas för ALLA ligans matcher, så att HV71:s spelare kan jämföras med SHL:s spelare på samma position.

Det SHL inte ger (kontrollerat dec 2026): spelare på isen vid vanliga skott, byten och istid
per period eller spelläge. Därför räknas inga skott- eller xG-mått "på isen", bara mål.

Allt som beror på urvalet (filter, form) räknas i webbläsaren ur matchloggarna här.
Jämförelsen med ligan (bra/medel/dålig) använder samma formler här och i webbläsaren:
  krympt takt per 60 = (x + snitt·K) / (timmar + K), K = PRIOR_MIN/60
  avslut             = 100·(mål − förväntade) / (skott + PRIOR_SHOTS)
  mål på isen        = (MF + PRIOR_GOALS/2) / (MF + ME + PRIOR_GOALS) − lagets andel utan honom
  målvakt            = 100·(förväntade − insläppta) / (skott på mål + PRIOR_SHOTS)
  defensiv           = 100·(förväntade − insläppta på isen) / (förväntade + PRIOR_GOALS), 5 mot 5,
                       förväntade = lagets 5v5-mål emot i matchen × spelarens istid / 60 min
"""
import json
import os

REFETCH_HOURS = 36
from gr import GR
MIN_TOI = GR['min_istid'] * 60   # sekunder: med i ligajämförelsen (hv71/granser.js)
MIN_SOG_GK = GR['min_skott_mv']    # skott på mål emot: målvakter i ligajämförelsen (hv71/granser.js)
MIN_FO = GR['min_tekningar']    # tekningar: med i tekningsplaceringen (hv71/granser.js)
PRIOR_MIN = 100
PRIOR_SHOTS = 100
PRIOR_GOALS = 10


def toi_sec(s):
    try:
        m, sec = str(s).split(':')[:2]
        return int(m) * 60 + int(sec)
    except (ValueError, AttributeError):
        return 0


def num(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def fetch_game(B, season_code, gid, start, log):
    """Spelarstatistik + spelare på isen vid mål för en match, via cachen."""
    import datetime as dt
    cdir = os.path.join(B.ROOT, B.CONFIG['cache_dir'], season_code, 'spelare')
    os.makedirs(cdir, exist_ok=True)
    path = os.path.join(cdir, gid + '.json')
    recent = False
    try:
        age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(start.replace('Z', '+00:00'))).total_seconds()
        recent = age < REFETCH_HOURS * 3600
    except Exception:  # noqa: BLE001
        pass
    if os.path.exists(path) and not recent:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
        if data.get('v') == 2:
            return data
    ps = B.get(f'/gameday/player-stats/{gid}') or {}
    pbp = B.get(f'/gameday/play-by-play/{gid}') or []
    data = {'v': 2, 'sk': {}, 'gk': {}, 'goals': []}
    for side, key in (('h', 'homeTeamValue'), ('a', 'awayTeamValue')):
        names = (ps.get('players') or {}).get(key) or {}
        gnames = (ps.get('goalkeepers') or {}).get(key) or {}
        rows = []
        for r in (ps.get('stats') or {}).get(key) or []:
            info = r.get('info') or {}
            if info.get('period', 0) != 0:
                continue
            pid = str(info.get('playerId'))
            rows.append({'pid': pid, 'name': (names.get(pid) or {}).get('fullName', ''), 'nr': num(r.get('NR')), 'pos': r.get('POS'),
                         'line': num(r.get('LINE')), 'toi': toi_sec(r.get('TOI')), 'g': num(r.get('G')),
                         'a': num(r.get('A')), 'sog': num(r.get('SOG')), 'pim': num(r.get('PIM')),
                         'hits': num(r.get('Hits')), 'bks': num(r.get('BkS')), 'fow': num(r.get('FOW')), 'fol': num(r.get('FOL'))})
        data['sk'][side] = rows
        gk = []
        for r in (ps.get('gkStats') or {}).get(key) or []:
            info = r.get('info') or {}
            if info.get('period', 0) != 0:
                continue
            pid = str(info.get('playerId'))
            gk.append({'pid': pid, 'name': (gnames.get(pid) or {}).get('fullName', ''), 'nr': num(r.get('NR'))})
        data['gk'][side] = gk
    for e in pbp:
        if e.get('type') != 'goal':
            continue
        place = (e.get('eventTeam') or {}).get('place')
        if place not in ('home', 'away'):
            continue
        data['goals'].append({'p': B.period(e.get('period')), 't': B.clock(e.get('time')), 's': 'h' if place == 'home' else 'a',
                              'pop': [str(x.get('playerId')) for x in e.get('pop') or []],
                              'nep': [str(x.get('playerId')) for x in e.get('nep') or []]})
    if not data['sk'].get('h') and not data['sk'].get('a'):
        log('  spelarstatistik saknas', gid)
        return None
    B.save_json(path, data, compact=True)
    return data


def goalie_toi(ev, side):
    """Sekunder i mål per målvakt, ur målvaktshändelserna (in/ut, även uttagen målvakt)."""
    end = max([e['T'] for e in ev] + [3600])
    ks = sorted([e for e in ev if e['k'] == 'K' and e['s'] == side], key=lambda e: (e['T'], e['in']))
    out, cur, since = {}, None, 0
    for e in ks:
        if cur is not None:
            out[cur] = out.get(cur, 0) + max(0, e['T'] - since)
        cur, since = (str(e['pid']) if e['in'] else None), e['T']
    if cur is not None:
        out[cur] = out.get(cur, 0) + max(0, end - since)
    return out


def blank_shooter():
    return {'c': 0, 'sog': 0, 'ixg': 0.0, 'g': 0, 'gx': 0, 'a1': 0, 'a2': 0, 'xs': []}


def game_parts(g, att, pd, side):
    """Allt som behövs per lag och match: skyttar, mål på isen (alla/5v5), lagets 5v5-mål, målvakter."""
    per = {}
    for a in att:
        if a['side'] != side:
            continue
        if a['pid']:
            p = per.setdefault(str(a['pid']), blank_shooter())
            p['c'] += 1
            p['sog'] += a['on_goal']
            p['ixg'] += a['xg']
            p['g'] += a['goal']
            if not a['ps'] and not a['en'] and a['xg'] > 0:
                p['xs'].append(round(a['xg'], 3))
                p['gx'] += a['goal']
        if a['goal']:
            for i, (pid, _pn) in enumerate(a['as'][:2]):
                if pid:
                    per.setdefault(str(pid), blank_shooter())['a1' if i == 0 else 'a2'] += 1
    state = {}
    team5 = [0, 0]   # lagets mål för / emot i 5 mot 5
    for a in att:
        if a['goal']:
            st5 = a['st'] == '5v5' and not a['en']
            state[(a['p'], a['T'] - (a['p'] - 1) * 1200, a['side'])] = st5
            if st5:
                team5[0 if a['side'] == side else 1] += 1
    onice = {}
    for gl in pd['goals']:
        if gl['p'] >= 5 or gl['p'] <= 0:   # straffläggning (ibland som "period 0")
            continue
        st5 = state.get((gl['p'], gl['t'], gl['s']), False)
        scored = gl['s'] == side
        for pid in (gl['pop'] if scored else gl['nep']):
            o = onice.setdefault(pid, [0, 0, 0, 0])   # MF, ME, MF5, ME5
            o[0 if scored else 1] += 1
            if st5:
                o[2 if scored else 3] += 1
    keys = {(gl['p'], gl['t'], gl['s']) for gl in pd['goals'] if 0 < gl['p'] < 5 and 3 <= len(gl['pop']) <= 7}
    chk = {'goals_without_onice': sum(1 for k in state if k not in keys),
           'goal_mismatch': sum(1 for r in pd['sk'].get(side) or [] if r['pos'] != 'GK' and r['g'] != per.get(r['pid'], {}).get('g', 0))}
    # målvakter (skott från motståndaren)
    gstat = {}
    for a in att:
        if a['side'] == side or a['en'] or a['blocked'] or a['ps']:
            continue
        gk = a['gk']
        if not gk or gk[0] == '?':
            continue
        x = gstat.setdefault(str(gk[0]), {'fa': 0, 'sa': 0, 'ga': 0, 'xga': 0.0, 'var': 0.0})
        x['fa'] += 1
        x['sa'] += a['on_goal']
        x['ga'] += a['goal']
        x['xga'] += a['xg']
        x['var'] += a['xg'] * (1 - a['xg'])
    gtoi = goalie_toi(g['data']['ev'], side)
    return per, onice, team5, gstat, gtoi, chk


def pctile_list(v):
    return sorted(round(x, 4) for x in v)


def grp_of(pos_counts):
    pos = max(pos_counts, key=pos_counts.get)
    return pos, ('D' if pos in ('LD', 'RD', 'D') else 'F')


def run(B, ctx, out, log):
    season_code = ctx['season_code']

    # ---------- hela ligan: hämta och summera per spelare ----------
    L = {}     # pid -> summering för ligajämförelsen
    LG = {}    # målvakter
    TF = {}    # tekningar per lag: [vunna, förlorade]
    fetched_fail = 0
    pdata = {}
    for item in ctx['league']:
        g, att = item['g'], item['att']
        try:
            pd = fetch_game(B, season_code, g['uuid'], g['start'], log)
        except Exception as e:  # noqa: BLE001
            log('  spelardata kunde inte hämtas', g['uuid'], e)
            pd = None
        if not pd:
            fetched_fail += 1
            continue
        pdata[g['uuid']] = pd
        for side in ('h', 'a'):
            per, onice, team5, gstat, _gtoi, _chk = game_parts(g, att, pd, side)
            team_name = (g.get('home' if side == 'h' else 'away') or {}).get('name', '')
            for r in pd['sk'].get(side) or []:
                if r['pos'] == 'GK' or r['toi'] <= 0:
                    continue
                s = L.setdefault(r['pid'], {'pos': {}, 'toi': 0, 'ixg': 0.0, 'c': 0, 'p1': 0, 'gx': 0, 'sxg': 0.0, 'n': 0,
                                            'gf5': 0, 'ga5': 0, 'tgf5': 0, 'tga5': 0, 'xga5': 0.0, 'xs2': 0.0,
                                            'pts': 0, 'gp': 0, 'name': '', 'team': '', 'fow': 0, 'fol': 0})
                s['fow'] += r['fow']
                s['fol'] += r['fol']
                tf = TF.setdefault(team_name, [0, 0])
                tf[0] += r['fow']
                tf[1] += r['fol']
                s['name'] = r['name'] or s['name']
                s['team'] = team_name or s['team']
                s['gp'] += 1
                s['pos'][r['pos']] = s['pos'].get(r['pos'], 0) + 1
                p = per.get(r['pid'], blank_shooter())
                o = onice.get(r['pid'], [0, 0, 0, 0])
                s['toi'] += r['toi']
                s['ixg'] += p['ixg']
                s['c'] += p['c']
                s['p1'] += p['g'] + p['a1']
                s['pts'] += p['g'] + p['a1'] + p['a2']
                s['gx'] += p['gx']
                s['sxg'] += sum(p['xs'])
                s['n'] += len(p['xs'])
                s['xs2'] += sum(x * x for x in p['xs'])
                s['gf5'] += o[2]
                s['ga5'] += o[3]
                s['tgf5'] += team5[0]
                s['tga5'] += team5[1]
                s['xga5'] += team5[1] * r['toi'] / 3600   # förväntade insläppta på isen: lagets 5v5-mål emot × hans andel av matchen
            gnames = {x['pid']: x['name'] for x in pd['gk'].get(side) or []}
            for pid, x in gstat.items():
                k = LG.setdefault(pid, {'sa': 0, 'ga': 0, 'xga': 0.0, 'var': 0.0, 'name': '', 'team': ''})
                k['name'] = gnames.get(pid) or k['name']
                k['team'] = team_name or k['team']
                k['sa'] += x['sa']
                k['ga'] += x['ga']
                k['xga'] += x['xga']
                k['var'] += x['var']
    log(f'  ligan: {len(pdata)} matcher med spelardata ({fetched_fail} saknas)')

    # positionssnitt (krympningen) och fördelningar bland spelare med minst 100 minuter
    mu = {}
    for grp in ('F', 'D'):
        rows = [s for s in L.values() if grp_of(s['pos'])[1] == grp]
        h = sum(s['toi'] for s in rows) / 3600
        mu[grp] = {k: (sum(s[k] for s in rows) / h if h else 0) for k in ('ixg', 'c', 'p1')}
    K = PRIOR_MIN / 60
    ref = {}
    for grp in ('F', 'D'):
        rows = [s for s in L.values() if grp_of(s['pos'])[1] == grp and s['toi'] >= MIN_TOI]
        d = {'ixg60': [], 'c60': [], 'p160': [], 'fin': [], 'onrel': [], 'def': []}
        for s in rows:
            h = s['toi'] / 3600
            for k, key in (('ixg', 'ixg60'), ('c', 'c60'), ('p1', 'p160')):
                d[key].append((s[k] + mu[grp][k] * K) / (h + K))
            d['fin'].append(100 * (s['gx'] - s['sxg']) / (s['n'] + PRIOR_SHOTS))
            d['def'].append(100 * (s['xga5'] - s['ga5']) / (s['xga5'] + PRIOR_GOALS))
            off_f, off_a = s['tgf5'] - s['gf5'], s['tga5'] - s['ga5']
            if off_f + off_a > 0:
                on_sh = (s['gf5'] + PRIOR_GOALS / 2) / (s['gf5'] + s['ga5'] + PRIOR_GOALS)
                d['onrel'].append(100 * (on_sh - off_f / (off_f + off_a)))
        ref[grp] = {k: pctile_list(v) for k, v in d.items()}
        ref[grp]['n'] = len(rows)
    # ---------- Empirisk Bayes: hur mycket skiljer sig spelarna verkligen, och hur mycket är slump?
    # För varje mått: x = spelarens värde, v = slumpens varians i x. Ligans verkliga spridning
    # tau² = var(x) − medel(v). Webbläsaren krymper varje spelare: snitt + tau²/(tau²+v)·(x − snitt)
    # och anger var den skattningen hamnar i ligans fördelning (normalfördelning med snitt och tau).
    def eb(pairs):
        pairs = [(x, v) for x, v in pairs if v > 0]
        if len(pairs) < 10:
            return None
        n = len(pairs)
        m = sum(x for x, _ in pairs) / n
        var = sum((x - m) ** 2 for x, _ in pairs) / (n - 1)
        noise = sum(v for _, v in pairs) / n
        tau2 = max(var - noise, var * 0.02)
        return {'mu': round(m, 5), 'tau': round(tau2 ** 0.5, 5), 'n': n, 'rel': round(tau2 / var, 3)}
    ebo, top = {}, {}
    MIN_BEST = 300 * 60    # minst så här mycket istid för att kunna vara "bäst i SHL" (mindre ger turvinnare)
    for grp in ('F', 'D'):
        allp = [s for s in L.values() if grp_of(s['pos'])[1] == grp]
        rows = [s for s in allp if s['toi'] >= MIN_TOI]
        h = lambda s: s['toi'] / 3600   # noqa: E731
        H = sum(h(s) for s in rows)
        avg = {'pts60': sum(s['pts'] for s in rows) / H, 'xg60': sum(s['ixg'] for s in rows) / H,
               'ga60': sum(s['ga5'] for s in rows) / H, 'toi': sum(s['toi'] / s['gp'] for s in rows) / len(rows)}
        ebo[grp] = {
            'pts': eb([(s['pts'] / h(s), avg['pts60'] / h(s)) for s in rows]),
            'off': eb([(s['ixg'] / h(s), s['xs2'] / h(s) ** 2) for s in rows]),
            'ga': eb([(s['ga5'] / h(s), avg['ga60'] / h(s)) for s in rows]),
        }
        cand = [s for s in allp if s['toi'] >= MIN_BEST]

        def best(fn, low=False):
            if not cand:
                return None
            b = (min if low else max)(cand, key=fn)
            return {'name': b['name'], 'team': b['team'], 'v': round(fn(b), 3)}
        # Ligans osäkerhetsjusterade värden (samma krympning som i webbläsaren) – för "plats X av N"
        def post(m, pairs):
            if not m:
                return []
            t2 = m['tau'] ** 2
            return sorted((round(m['mu'] + t2 / (t2 + v) * (x - m['mu']), 5) for x, v in pairs), reverse=True)
        ebo[grp]['rank'] = {
            'pts': post(ebo[grp]['pts'], [(s['pts'] / h(s), avg['pts60'] / h(s)) for s in rows]),
            'off': post(ebo[grp]['off'], [(s['ixg'] / h(s), s['xs2'] / h(s) ** 2) for s in rows]),
        }
        top[grp] = {
            'toi': {'avg': round(avg['toi'], 1), 'best': best(lambda s: s['toi'] / s['gp'])},
            'pts60': {'avg': round(avg['pts60'], 3), 'best': best(lambda s: s['pts'] / h(s))},
            'xg60': {'avg': round(avg['xg60'], 3), 'best': best(lambda s: s['ixg'] / h(s))},
            'ga60': {'avg': round(avg['ga60'], 3), 'best': best(lambda s: s['ga5'] / h(s), low=True)},
            'n': len(rows),
        }
    gk_rows = [k for k in LG.values() if k['sa'] >= MIN_SOG_GK]
    ebo['G'] = {'sv': eb([(100 * (k['xga'] - k['ga']) / k['sa'], 1e4 * k['var'] / k['sa'] ** 2) for k in gk_rows])}
    if ebo['G']['sv']:
        m = ebo['G']['sv']
        t2 = m['tau'] ** 2
        ebo['G']['rank'] = sorted((round(m['mu'] + t2 / (t2 + v) * (x - m['mu']), 5) for x, v in
                                   [(100 * (k['xga'] - k['ga']) / k['sa'], 1e4 * k['var'] / k['sa'] ** 2) for k in gk_rows]), reverse=True)
    # Tekningar: andel vunna, krympt mot 50 % (binomial slump p(1−p)/n)
    fo_rows = [s for s in L.values() if s['fow'] + s['fol'] >= MIN_FO]
    fo_eb = eb([(s['fow'] / (s['fow'] + s['fol']), 0.25 / (s['fow'] + s['fol'])) for s in fo_rows])
    hv_name = ''
    if ctx['games']:
        g0 = ctx['games'][0]
        hv_name = (g0['g'].get('home' if g0['side'] == 'h' else 'away') or {}).get('name', '')
    fo = {'min': MIN_FO, 'eb': fo_eb, 'n': len(fo_rows), 'hv': hv_name,
          'teams': sorted(({'team': t, 'w': v[0], 'l': v[1]} for t, v in TF.items() if t), key=lambda x: -x['w'] / max(1, x['w'] + x['l']))}
    if fo_eb:
        t2 = fo_eb['tau'] ** 2
        fo['rank'] = sorted((round(fo_eb['mu'] + t2 / (t2 + 0.25 / (s['fow'] + s['fol'])) * (s['fow'] / (s['fow'] + s['fol']) - fo_eb['mu']), 5)
                             for s in fo_rows), reverse=True)
        best = max(fo_rows, key=lambda s: s['fow'] / (s['fow'] + s['fol']) if s['fow'] + s['fol'] >= 150 else 0)
        fo['best'] = {'name': best['name'], 'team': best['team'], 'v': round(100 * best['fow'] / (best['fow'] + best['fol']), 1),
                      'n': best['fow'] + best['fol']}
    gbest = [k for k in LG.values() if k['sa'] >= 2 * MIN_SOG_GK]
    sa_tot = sum(k['sa'] for k in gk_rows)
    top['G'] = {'sv': {'avg': round(100 - 100 * sum(k['ga'] for k in gk_rows) / sa_tot, 2) if sa_tot else None,
                       'best': ({'name': b['name'], 'team': b['team'], 'v': round(100 - 100 * b['ga'] / b['sa'], 2)}
                                if (b := max(gbest, key=lambda k: 1 - k['ga'] / k['sa'], default=None)) else None)},
                'n': len(gk_rows)}
    ref['G'] = {'svax': pctile_list(100 * (k['xga'] - k['ga']) / (k['sa'] + PRIOR_SHOTS) for k in LG.values() if k['sa'] >= MIN_SOG_GK)}
    ref['G']['n'] = len(ref['G']['svax'])

    # ---------- HV71: matchloggar ----------
    games, skaters, goalies = [], {}, {}
    missing = 0
    for gi, gm in enumerate(ctx['games']):
        g, att, side = gm['g'], gm['att'], gm['side']
        hvg = out['hv']['games'][gi]
        games.append({'date': hvg['date'], 'uuid': hvg['uuid'], 'opp': hvg['opp'], 'home': hvg['home'], 'res': hvg['res'],
                      'gf': hvg['gf'], 'ga': hvg['ga'], 'gf5': hvg['gf5'], 'ga5': hvg['ga5'], 'toi_ok': None})
        pd = pdata.get(g['uuid'])
        if not pd:
            missing += 1
            continue
        rows = pd['sk'].get(side) or []
        tot = sum(r['toi'] for r in rows)
        games[-1]['toi_ok'] = tot >= 285 * 60
        games[-1]['toi_sum'] = round(tot / 60, 1)
        per, onice, team5, gstat, gtoi, chk = game_parts(g, att, pd, side)
        games[-1]['chk'] = chk
        for r in rows:
            if r['pos'] == 'GK' or r['toi'] <= 0:
                continue
            s = skaters.setdefault(r['pid'], {'pid': r['pid'], 'name': r['name'], 'nr': r['nr'], 'pos': {}, 'log': []})
            s['pos'][r['pos']] = s['pos'].get(r['pos'], 0) + 1
            if r['name']:
                s['name'] = r['name']
            if r['nr']:
                s['nr'] = r['nr']
            p = per.get(r['pid'], blank_shooter())
            o = onice.get(r['pid'], [0, 0, 0, 0])
            # [match, istid (s), femma, mål, a1, a2, skottförsök, skott på mål, ixG, (reserv), (reserv),
            #  MF, ME, MF5, ME5, tacklingar, blockerade, tekn vunna, tekn förlorade, utv.min,
            #  skottens xG (utan straffar och tom kasse), mål på just de skotten]
            s['log'].append([gi, r['toi'], r['line'], p['g'], p['a1'], p['a2'], p['c'], p['sog'], round(p['ixg'], 3), 0, 0,
                             o[0], o[1], o[2], o[3], r['hits'], r['bks'], r['fow'], r['fol'], r['pim'], p['xs'], p['gx']])
        gnr = {x['pid']: x for x in pd['gk'].get(side) or []}
        for pid in set(gtoi) | set(gstat):
            t = gtoi.get(pid, 0)
            x = gstat.get(pid, {'fa': 0, 'sa': 0, 'ga': 0, 'xga': 0.0, 'var': 0.0})
            if t <= 0 and x['fa'] == 0:
                continue
            info = gnr.get(pid, {})
            gname = info.get('name') or next((a['gk'][1] for a in att if a['gk'] and str(a['gk'][0]) == pid), '')
            k = goalies.setdefault(pid, {'pid': pid, 'name': gname, 'nr': info.get('nr', 0), 'log': []})
            if info.get('nr'):
                k['nr'] = info['nr']
            # [match, istid (s), skott ej blockerade, skott på mål, insläppta, xG emot, varians]
            k['log'].append([gi, t, x['fa'], x['sa'], x['ga'], round(x['xga'], 3), round(x['var'], 3)])

    season_toi = fetch_season_toi(B, len(games), log)
    cx, cx_ref, cx_raw = corsi(B, len(games), log)
    gcx = match_corsi(B, season_code, games, {s['name']: cx_raw[s['name']] for s in skaters.values() if s['name'] in cx_raw}, cx_ref, log,
                      next(([g['cf5'], g['ca5']] for g in out['hv']['games'] if g['uuid'] == games[-1]['uuid']), None) if games else None)
    by_name = {s['name']: s['pid'] for s in skaters.values()}
    gcx_out = {u: {by_name[n]: v for n, v in rows.items() if n in by_name} for u, rows in gcx.items()}
    sk_out = []
    for s in skaters.values():
        pos, grp = grp_of(s['pos'])
        row = {'pid': s['pid'], 'name': s['name'], 'nr': s['nr'], 'pos': pos, 'grp': grp, 'log': s['log']}
        if s['name'] in season_toi:
            row['season'] = season_toi[s['name']]
        if s['name'] in cx:
            row['cx'] = cx[s['name']]
        sk_out.append(row)
    sk_out.sort(key=lambda s: -sum(x[1] for x in s['log']))
    gk_out = sorted(goalies.values(), key=lambda k: -sum(x[1] for x in k['log']))
    # Var i kassen (hela säsongen): målsektion 1–9 sett från skytten + x = ur position/tom kasse
    NET = ctx.get('net') or {}
    for row, key in [(r_, 'sh') for r_ in sk_out] + [(r_, 'gk') for r_ in gk_out]:
        rec = {str(k): v for k, v in NET.get(key, {}).items()}.get(str(row['pid']))
        if rec:
            row['net'] = {'n': rec['n'], 'x': rec['x']}
    res = {
        'updated': out['updated'], 'season': out['season'], 'team': out['team'],
        'games': games, 'gcx': gcx_out, 'skaters': sk_out, 'goalies': gk_out, 'missing_games': missing,
        'net_league': NET.get('league'),
        'league': {'games': len(pdata), 'eb': ebo, 'top': top, 'fo': fo, 'mu': {k: {kk: round(vv, 4) for kk, vv in v.items()} for k, v in mu.items()},
                   'ref': ref, 'cx': cx_ref, 'prior': {'min': PRIOR_MIN, 'shots': PRIOR_SHOTS, 'goals': PRIOR_GOALS},
                   'min_toi': MIN_TOI // 60, 'min_sog_gk': MIN_SOG_GK},
        'xg_model': {'mode': out['model']['mode'], 'auc': (out['model'].get('test') or {}).get('auc')},
    }
    path = os.path.join(B.ROOT, 'data', 'hv71', 'players.json')
    try:
        with open(path, encoding='utf-8') as f:
            old = json.load(f)
        old.pop('updated', None)
        cmp = dict(res)
        cmp.pop('updated', None)
        if json.loads(json.dumps(cmp, ensure_ascii=False)) == old:
            log('Spelarsidan: inga förändringar.')
            return
    except Exception:  # noqa: BLE001
        pass
    B.save_json(path, res)
    log(f'Spelarsidan: {len(sk_out)} utespelare, {len(gk_out)} målvakter, {len(games)} matcher; '
        f'ligajämförelse {ref["F"]["n"]} forwards, {ref["D"]["n"]} backar, {ref["G"]["n"]} målvakter')


def fnum(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def corsi(B, n_games, log):
    """Corsi/Fenwick/PDO per spelare ur SHL:s egen statistik (players_extendedMetrics, hela säsongen).

    Kontrollerat 19 dec 2026: siffrorna gäller 5 mot 5 (spelarnas CF/5 = lagets CF), men TOI_GP är total istid.
    Per 60 räknas därför på istid i lika styrka (total − PP − BP, inkl. 4 mot 4) – en uppskattning.
    "Utan honom" = lagets skottförsök (teams_extendedMetrics) minus hans.
    Lag där SHL har nollor i Fenwick/PDO (Luleå, Timrå i dec 2026) får ingen PDO.
    Returnerar (per HV71-spelare efter namn, ligajämförelse) eller ({}, None).
    """
    try:
        ssgt = B.get('/sports-v2/season-series-game-types-filter').get('ssgtUuid')
        rows = lambda k: ((B.get(f'/statistics-v2/stats-info/{k}', {'ssgtUuid': ssgt, 'count': 1000}) or [{}])[0].get('stats') or [])  # noqa: E731
        em, tm, toi = rows('players_extendedMetrics'), rows('teams_extendedMetrics'), rows('players_timeOnIce')
    except Exception as e:  # noqa: BLE001
        log('  corsi saknas:', e)
        return {}, None, {}
    team = {(r.get('info') or {}).get('teamCode'): r for r in tm}
    hv = team.get(B.CONFIG['team_code'])
    if not em or not hv or num(hv.get('GP')) > n_games or num(hv.get('CF')) <= 0:
        log('  corsi: inga eller orimliga siffror från SHL, används inte')
        return {}, None, {}
    es = {}
    for r in toi:
        i = r.get('info') or {}
        es[(i.get('uuid'), i.get('teamCode'))] = (toi_sec(r.get('TOI_GP')) - toi_sec(r.get('PPTOI_GP')) - toi_sec(r.get('SHTOI_GP')),
                                                 'D' if i.get('position') == 'D' else ('G' if i.get('position') == 'GK' else 'F'))
    out, lg = {}, {'F': [], 'D': []}
    for r in em:
        i = r.get('info') or {}
        tc = i.get('teamCode')
        t = team.get(tc)
        e = es.get((i.get('uuid'), tc))
        gp, cf, ca = num(r.get('GP')), num(r.get('CF')), num(r.get('CA'))
        if not t or not e or e[1] == 'G' or gp <= 0 or cf + ca <= 0:
            continue
        ocf, oca = num(t.get('CF')) - cf, num(t.get('CA')) - ca
        on = cf / (cf + ca)
        off = ocf / (ocf + oca) if ocf + oca > 0 and ocf >= 0 and oca >= 0 else None
        h = gp * max(e[0], 0) / 3600
        fen = num(r.get('FF')) + num(r.get('FA')) > 0
        x = {'gp': gp, 'cf': cf, 'ca': ca, 'on': round(100 * on, 2), 'off': round(100 * off, 2) if off is not None else None,
             'rel': round(100 * (on - off), 2) if off is not None else None, 'cfc': round(fnum(r.get('CloseCF_Perc')), 2),
             'es': max(e[0], 0), 'cf60': round(cf / h, 2) if h else None, 'ca60': round(ca / h, 2) if h else None,
             'pdo': round(fnum(r.get('PDO')), 2) if fen else None, 'oig': round(fnum(r.get('OnIceGoal_Perc')), 2) if fen else None,
             'sv': round(fnum(r.get('OnIceSvs_Perc')), 2) if fen else None}
        if h * 60 >= MIN_TOI / 60:
            lg[e[1]].append((x, h))
        if tc == B.CONFIG['team_code']:
            out[(i.get('fullName') or '').strip()] = x
    ref = {'hv_gp': int(num(hv.get('GP'))), 'min': MIN_TOI // 60, 'nofen': sorted(tc for tc, t in team.items() if num(t.get('FF')) + num(t.get('FA')) <= 0)}
    for grp, L in lg.items():
        H = sum(h for _, h in L)
        ref[grp] = {'n': len(L), 'rel': pctile_list(x['rel'] for x, _ in L if x['rel'] is not None),
                    'ca60': pctile_list(x['ca60'] for x, _ in L), 'cf60': pctile_list(x['cf60'] for x, _ in L),
                    'ca60avg': round(sum(x['ca'] for x, _ in L) / H, 2) if H else None,
                    'cf60avg': round(sum(x['cf'] for x, _ in L) / H, 2) if H else None}
    log(f'  corsi: {len(out)} HV71-spelare, ligajämförelse {ref["F"]["n"]} forwards, {ref["D"]["n"]} backar'
        + (f' (utan Fenwick/PDO: {", ".join(ref["nofen"])})' if ref['nofen'] else ''))
    # Alla spelare efter namn, oavsett lag: SHL kan lista en spelare som bytt till HV71 under sitt gamla lag
    # (Oskar Olausson står som FHC i dec 2026). Namn som finns två gånger tas inte med.
    raw, dup = {}, set()
    for r in em:
        n = ((r.get('info') or {}).get('fullName') or '').strip()
        if n in raw:
            dup.add(n)
        raw[n] = [int(num(r.get('GP'))), int(num(r.get('CF'))), int(num(r.get('CA')))]
    raw = {n: v for n, v in raw.items() if n and n not in dup}
    return out, ref, raw


def match_corsi(B, season_code, games, cur, cx_ref, log, team5=None):
    """Skottförsök på isen (Corsi, 5 mot 5) per spelare och match.

    SHL ger bara säsongssiffror per spelare (players_extendedMetrics), men de uppdateras efter varje match.
    Skillnaden mellan två körningar med exakt en HV71-match emellan = den matchens siffror per spelare.
    Ögonblicksbilden sparas i cachen (corsi_match.json). Går två matcher mellan körningarna kan de inte
    skiljas åt, och de matcherna får inga siffror. Kontrollerat 19 dec 2026 mot HV71–Frölunda:
    spelarnas skottförsök / 5 = lagets 5 mot 5 ur matchhändelserna.
    Kvällskörningarna (live.py sätter B.CORSI_KOLL) godtar bara siffror som stämmer med lagets skottförsök i 5 mot 5
    (team5 = [för, emot]). Annars är SHL troligen inte klara: då sparas inget, och nästa körning provar igen.
    cur = {namn: [matcher, för, emot]} för HV71:s spelare just nu. Returnerar {match-uuid: {namn: [för, emot]}}.
    """
    path = os.path.join(B.ROOT, B.CONFIG['cache_dir'], season_code, 'corsi_match.json')
    try:
        with open(path, encoding='utf-8') as f:
            st = json.load(f)
    except Exception:  # noqa: BLE001
        st = {}
    done = st.get('games') or {}
    snap = st.get('snap')
    gp = (cx_ref or {}).get('hv_gp')
    if not cur or not gp:
        return done
    if snap:
        n0 = snap['gp']
        if gp == n0 + 1 and gp <= len(games):
            uuid = games[gp - 1]['uuid']
            rows = {}
            for n, (g1, f1, a1) in cur.items():
                g0, f0, a0 = snap['p'].get(n, [0, 0, 0])
                if g1 == g0 + 1 and f1 >= f0 and a1 >= a0:
                    rows[n] = [f1 - f0, a1 - a0]
            if getattr(B, 'CORSI_KOLL', False) and not corsi_ok(rows, team5):
                log('  skottförsök på isen: SHL:s siffror är inte klara än, provar igen senare')
                return done
            if rows and uuid not in done:
                done[uuid] = rows
                log(f'  skottförsök på isen: {len(rows)} spelare i matchen mot {games[gp - 1]["opp"]}')
        elif gp > n0 + 1:
            log(f'  skottförsök på isen: {gp - n0} matcher sedan förra körningen, går inte att dela upp')
    st = {'snap': {'gp': gp, 'p': cur}, 'games': done}
    B.save_json(path, st)
    return done


def corsi_ok(rows, team5):
    """Fem utespelare på isen: spelarnas summa / 5 ska vara nära lagets skottförsök i 5 mot 5."""
    if not rows or not team5:
        return False
    return all(abs(sum(v[i] for v in rows.values()) / 5 - team5[i]) <= max(2, 0.05 * team5[i]) for i in (0, 1))


def fetch_season_toi(B, n_games, log):
    """Säsongens istid per match, i powerplay och boxplay (SHL:s egen statistik, bara hela säsongen)."""
    try:
        ssgt = B.get('/sports-v2/season-series-game-types-filter').get('ssgtUuid')
        d = B.get('/statistics-v2/stats-info/players_timeOnIce', {'ssgtUuid': ssgt, 'count': 1000})
        rows = [x for x in (d or [{}])[0].get('stats', []) if (x.get('info') or {}).get('teamCode') == B.CONFIG['team_code']]
    except Exception as e:  # noqa: BLE001
        log('  säsongsistid saknas:', e)
        return {}
    if not rows or max(int(x.get('GP') or 0) for x in rows) > n_games:
        log('  säsongsistiden verkar gälla en annan säsong, används inte')
        return {}
    return {(x['info'].get('fullName') or '').strip(): {
        'gp': int(x.get('GP') or 0), 'toi': toi_sec(x.get('TOI_GP')),
        'pp': toi_sec(x.get('PPTOI_GP')), 'sh': toi_sec(x.get('SHTOI_GP'))} for x in rows}
