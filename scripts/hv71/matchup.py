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
import os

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
FORMAT = 3          # ändras när inläggets upplägg ändras, så att befintliga inför-inlägg skrivs om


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


def compute(out, ctx, up):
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
    mean = lambda k: sum(r[k] for r in table if r.get(k) is not None) / max(1, sum(1 for r in table if r.get(k) is not None))  # noqa: E731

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
    rows = []
    for k, lbl, ex, hi, d_, unit in spec:
        a, b = H.get(k), O.get(k)
        rows.append({'label': lbl, 'ex': ex, 'hv': None if a is None else round(a, d_), 'opp': None if b is None else round(b, d_),
                     'unit': unit, 'dec': d_, 'higher': hi, 'mean': round(mean(k), d_),
                     'rank': [rank(table, k, hv, hi is not False), rank(table, k, opp, hi is not False)] if hi is not None else None})
    h2h = [{'date': g['date'], 'home': g['home'], 'won': g['won'], 'res': res_text(g, g['home']),
            'xgf': round(g['xgf'], 1), 'xga': round(g['xga'], 1)} for g in tg[hv] if g['opp'] == opp]
    fh, fo = form(tg[hv]), form(tg[opp])
    return {'game': up['uuid'], 'home': up['home'], 'opp': on, 'iso': up['iso'], 'when': when_txt,
            'p_win': round(up['p_win'], 3), 'p_ot': round(up['p_ot'], 3), 'xg': [round(up['xg_hv'], 2), round(up['xg_opp'], 2)],
            'teams': [team(H, hv), team(O, opp)], 'rows': rows, 'h2h': h2h,
            'net_league': (ctx.get('net') or {}).get('league'),
            'keys': keys_text(H, O, on, gk_all[hv], gk_all[opp], fo, mean), 'read': read_text(up['p_win'], on),
            'updated': dt.datetime.now(dt.timezone.utc).isoformat(timespec='minutes')}


def keys_text(H, O, on, gk_hv, gk_opp, fo, mean):
    hn = 'HV71'
    keys = []
    d = (H['xgfp5'] or 50) - (O['xgfp5'] or 50)
    if abs(d) >= 4:
        a, b = (hn, on) if d > 0 else (on, hn)
        keys.append((abs(d), f'{a} skapar klart mer 5 mot 5 än {b} ({sv(max(H["xgfp5"], O["xgfp5"]))} % mot {sv(min(H["xgfp5"], O["xgfp5"]))} % av chanserna). '
                             + ('HV71 behöver hålla undan framför eget mål.' if d < 0 else 'HV71 har övertaget i spelet.')))
    mpp, mpk = mean('ppp'), mean('pkp')
    if None not in (H['ppp'], O['pkp']):
        sc = (H['ppp'] - mpp) - (O['pkp'] - mpk)
        if sc >= 5:
            keys.append((sc, f'HV71:s powerplay ({sv(H["ppp"])} %) möter ett boxplay som släpper in mycket ({sv(O["pkp"])} %). Utvisningar på {on} kan bli dyra.'))
        elif sc <= -5:
            keys.append((-sc, f'{gen(on)} boxplay ({sv(O["pkp"])} %) är starkt och HV71:s powerplay ({sv(H["ppp"])} %) har haft det tungt. Räkna inte med powerplaymål.'))
    if None not in (O['ppp'], H['pkp']):
        sc = (O['ppp'] - mpp) - (H['pkp'] - mpk)
        if sc >= 5:
            keys.append((sc, f'{gen(on)} powerplay ({sv(O["ppp"])} %) är farligt mot HV71:s boxplay ({sv(H["pkp"])} %). Disciplin blir viktigt.'))
        elif sc <= -5:
            keys.append((-sc, f'HV71:s boxplay ({sv(H["pkp"])} %) står pall mot {gen(on)} powerplay ({sv(O["ppp"])} %), så utvisningar är inte det farligaste i den här matchen.'))
    gd = gk_hv - gk_opp
    if abs(gd) >= 5:
        better, worse = (hn, on) if gd > 0 else (on, hn)
        keys.append((abs(gd), f'Målvakterna skiljer sig: {gen(better)} har räddat klart mer än förväntat, {gen(worse)} inte.'))
    if H['pdo5'] is not None and H['pdo5'] <= 98.5:
        keys.append((2 * (100 - H['pdo5']), f'HV71 har gjort färre mål och släppt in fler än chanserna säger (PDO {sv(H["pdo5"])}). Det kan vara otur, men också svaga avslut eller svagt målvaktsspel.'))
    if O['pdo5'] is not None and O['pdo5'] >= 101.5:
        keys.append((2 * (O['pdo5'] - 100), f'{on} har fått ut mer än chanserna säger (PDO {sv(O["pdo5"])}). Det kan vara tur, men också skickliga avslut eller bra målvaktsspel.'))
    if fo and fo['xgp'] is not None and O['xgfp5'] is not None and abs(fo['xgp'] - O['xgfp5']) >= 4:
        up_ = fo['xgp'] > O['xgfp5']
        keys.append((abs(fo['xgp'] - O['xgfp5']), f'{on} är {"i stigande form" if up_ else "i sämre form än säsongen i stort"}: {sv(fo["xgp"])} % av chanserna de senaste {fo["n"]} matcherna.'))
    keys.sort(key=lambda k: -k[0])
    out = [t for _, t in keys[:3]] or ['Lagen är jämna på de flesta punkter. Dagsformen och målvakterna lär avgöra.']
    return [t.replace(' %', '\u00a0%') for t in out]


def read_text(p, on):
    k = ['noll', 'en', 'två', 'tre', 'fyra', 'fem', 'sex', 'sju', 'åtta', 'nio', 'tio'][round(p * 10)]
    if p >= 0.6:
        return f'HV71 är favorit och vinner ungefär {k} av tio sådana matcher, men i hockey kan ett enda mål vända allt.'
    if p >= 0.45:
        return f'Det här är jämnt på papperet. HV71 vinner ungefär {k} av tio sådana matcher, så dagsformen avgör.'
    if p >= 0.3:
        return f'{on} är favorit, men HV71 vinner ändå ungefär {k} av tio sådana matcher. Det är långt ifrån avgjort.'
    return f'HV71 är klar underdog och vinner ungefär {k} av tio sådana matcher. Poäng här vore en bonus.'


def build_text(data, note):
    """Det korta inför-inlägget. Allt annat finns på inför-sidan."""
    on, p = data['opp'], data['p_win']
    L = []
    if note:
        L += [f'*{note}*', '']
    if p >= 0.6:
        fav = f'HV71 är favorit och vinner i {round(p * 100)} % av fallen enligt modellen.'
    elif p <= 0.45:
        fav = f'{on} är favorit: HV71 vinner i {round(p * 100)} % av fallen enligt modellen.'
    else:
        fav = f'Det är jämnt: HV71 vinner i {round(p * 100)} % av fallen enligt modellen.'
    where = f'HV71 tar emot {on}' if data['home'] else f'HV71 gästar {on}'
    L += [f'{where} {data["when"]}. {fav}', '',
          f'**[Se hela genomgången: lagen mot varandra, formen, målvakterna och skyttarna →]({SITE}infor/)**', '',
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
    data = compute(out, ctx, up)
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
