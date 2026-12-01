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


def build_text(out, ctx, up, note):
    table = out['table']
    hv, opp = ctx['hv'], up['opp_uuid']
    H = next(r for r in table if r['uuid'] == hv)
    O = next(r for r in table if r['uuid'] == opp)
    hn, on = 'HV71', O['name']
    when_txt, _ = when(up['iso'])
    p = up['p_win']
    tg = ctx['team_games']
    fh, fo = form(tg[hv]), form(tg[opp])
    gk_sum = {t: sum(g['xga'] - g['ga'] for g in ctx['goalies'][t].values()) for t in (hv, opp)}
    mean = lambda k: sum(r[k] for r in table if r.get(k) is not None) / max(1, sum(1 for r in table if r.get(k) is not None))  # noqa: E731

    L = []
    if note:
        L.append(f'*{note}*')
        L.append('')
    if p >= 0.6:
        fav = f'Siffrorna säger att HV71 är favorit: laget vinner i {round(p * 100)} % av fallen enligt modellen.'
    elif p <= 0.45:
        fav = f'Siffrorna säger att {on} är favorit: HV71 vinner i {round(p * 100)} % av fallen enligt modellen.'
    else:
        fav = f'Siffrorna säger att det är en jämn match: HV71 vinner i {round(p * 100)} % av fallen enligt modellen.'
    where = f'HV71 tar emot {on}' if up['home'] else f'HV71 gästar {on}'
    L.append(f'{where} {when_txt}. {fav}')
    L.append('')

    L.append('## Vinstchans')
    L.append(f'- **HV71 vinner:** {round(p * 100)} % (inklusive övertid och straffar)')
    L.append(f'- **Matchen går till övertid:** {round(up["p_ot"] * 100)} %')
    L.append(f'- **Förväntade mål:** HV71 {sv(up["xg_hv"])} – {on} {sv(up["xg_opp"])}')
    L.append('')

    L.append('## Lagen sida vid sida')

    def edge(a, b, thr, higher=True):
        if a is None or b is None or abs(a - b) < thr:
            return 'Jämnt.'
        better = (a > b) == higher
        return f'Fördel {hn if better else on}.'
    L.append(f'- **Tabellen:** HV71 {ordn(H["pos"])} ({H["pts"]} p på {H["gp"]} matcher) · {on} {ordn(O["pos"])} ({O["pts"]} p på {O["gp"]})')
    L.append(f'- **Andel av chanserna 5 mot 5:** HV71 {sv(H["xgfp5"])} % · {on} {sv(O["xgfp5"])} %. {edge(H["xgfp5"], O["xgfp5"], 2)}')
    L.append(f'- **Andel av skottförsöken 5 mot 5:** HV71 {sv(H["cfp5"])} % · {on} {sv(O["cfp5"])} %. {edge(H["cfp5"], O["cfp5"], 2)}')
    L.append(f'- **Powerplay:** HV71 {sv(H["ppp"])} % · {on} {sv(O["ppp"])} %. {edge(H["ppp"], O["ppp"], 3)}')
    L.append(f'- **Boxplay:** HV71 {sv(H["pkp"])} % · {on} {sv(O["pkp"])} %. {edge(H["pkp"], O["pkp"], 3)}')
    L.append(f'- **Målvakterna jämfört med förväntat:** HV71 {sg(gk_sum[hv])} mål · {on} {sg(gk_sum[opp])} mål. {edge(gk_sum[hv], gk_sum[opp], 3)}')
    L.append(f'- **PDO (tur, snittet är 100):** HV71 {sv(H["pdo5"])} · {on} {sv(O["pdo5"])}')
    L.append('')

    L.append(f'## Formen, senaste {fh["n"] if fh else 10} matcherna')
    for name, f, row in ((hn, fh, H), (on, fo, O)):
        if f:
            trend = ''
            if f['xgp'] is not None and row['xgfp5'] is not None:
                dlt = f['xgp'] - row['xgfp5']
                trend = ' (på väg upp)' if dlt >= 3 else ' (på väg ner)' if dlt <= -3 else ''
            L.append(f'- **{name}:** {f["w"]} vinster på {f["n"]}, {sv(f["xgp"])} % av chanserna 5 mot 5{trend}. Säsongen: {sv(row["xgfp5"])} %.')
    L.append('')

    L.append('## Tidigare möten i år')
    h2h = [g for g in tg[hv] if g['opp'] == opp]
    if h2h:
        for g in h2h:
            L.append(f"- {day(g['date'])}, {'hemma' if g['home'] else 'borta'}: "
                     f"{'vinst' if g['won'] else 'förlust'} {res_text(g, g['home'])}. Chanser {sv(g['xgf'])}–{sv(g['xga'])}.")
    else:
        L.append('- Lagen har inte mötts än den här säsongen.')
    L.append('')

    L.append('## Målvakterna')
    for name, t in ((hn, hv), (on, opp)):
        st = ctx['starters'].get(t)
        if not st:
            continue
        gl = next((g for g in ctx['goalies'][t].values() if g['name'] == st['name']), None)
        if gl and gl['sa']:
            svp = 100 * (gl['sa'] - gl['ga']) / gl['sa']
            gs = gl['xga'] - gl['ga']
            L.append(f"- **{name}:** {st['name']} stod i mål senast. Räddningsprocent {sv(svp)} %, "
                     f"{sv(abs(gs))} mål {'bättre' if gs >= 0 else 'sämre'} än förväntat på {len(gl['games'])} matcher.")
        else:
            L.append(f"- **{name}:** {st['name']} stod i mål senast.")
    L.append('')

    L.append('## Farligaste skyttarna')
    for name, t in ((hn, hv), (on, opp)):
        top = sorted(ctx['players'][t].values(), key=lambda x: -x['ixg'])[:3]
        if top:
            L.append(f'- **{name}:** ' + ', '.join(f"{x['name']} ({x['g']} mål, {sv(x['ixg'])} förväntade)" for x in top))
    L.append('Förväntade mål (ixG) är vad skyttens egna chanser borde ha gett. Den som ligger under brukar komma ikapp.')
    L.append('')

    # --- Var matchen avgörs: välj de största skillnaderna
    keys = []
    d = (H['xgfp5'] or 50) - (O['xgfp5'] or 50)
    if abs(d) >= 4:
        a, b = (hn, on) if d > 0 else (on, hn)
        keys.append((abs(d), f'{a} skapar klart mer 5 mot 5 än {b} ({sv(max(H["xgfp5"], O["xgfp5"]))} % mot {sv(min(H["xgfp5"], O["xgfp5"]))} % av chanserna). '
                             + ('HV71 behöver hålla undan framför eget mål.' if d < 0 else 'Fortsätter HV71 så borde målen komma.')))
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
    gd = gk_sum[hv] - gk_sum[opp]
    if abs(gd) >= 5:
        better, worse = (hn, on) if gd > 0 else (on, hn)
        keys.append((abs(gd), f'Målvakterna skiljer sig: {gen(better)} har räddat klart mer än förväntat, {gen(worse)} inte.'))
    if H['pdo5'] is not None and H['pdo5'] <= 98.5:
        keys.append((2 * (100 - H['pdo5']), f'HV71 har haft otur i avsluten och i målet (PDO {sv(H["pdo5"])}). Spelar laget som vanligt finns det mål att hämta.'))
    if O['pdo5'] is not None and O['pdo5'] >= 101.5:
        keys.append((2 * (O['pdo5'] - 100), f'{on} har haft medvind (PDO {sv(O["pdo5"])}) och har fått ut mer än spelet motiverar.'))
    if fo and fo['xgp'] is not None and O['xgfp5'] is not None and abs(fo['xgp'] - O['xgfp5']) >= 4:
        up_ = fo['xgp'] > O['xgfp5']
        keys.append((abs(fo['xgp'] - O['xgfp5']), f'{on} är {"i stigande form" if up_ else "i sämre form än säsongen i stort"}: {sv(fo["xgp"])} % av chanserna de senaste {fo["n"]} matcherna.'))
    keys.sort(key=lambda k: -k[0])
    L.append('## Var matchen avgörs')
    if keys:
        for _, txt in keys[:3]:
            L.append(f'- {txt}')
    else:
        L.append('- Lagen är jämna på de flesta punkter. Dagsformen och målvakterna lär avgöra.')
    L.append('')

    k = ['noll', 'en', 'två', 'tre', 'fyra', 'fem', 'sex', 'sju', 'åtta', 'nio', 'tio'][round(p * 10)]
    if p >= 0.6:
        read = f'HV71 är favorit och vinner ungefär {k} av tio sådana matcher, men i hockey kan ett enda mål vända allt.'
    elif p >= 0.45:
        read = f'Det här är jämnt på papperet. HV71 vinner ungefär {k} av tio sådana matcher, så dagsformen avgör.'
    elif p >= 0.3:
        read = f'{on} är favorit, men HV71 vinner ändå ungefär {k} av tio sådana matcher. Det är långt ifrån avgjort.'
    else:
        read = f'HV71 är klar underdog och vinner ungefär {k} av tio sådana matcher. Poäng här vore en bonus.'
    L.append('## Så läser du det')
    L.append(read)
    L.append('')
    L.append(f'*Siffrorna är automatiskt framräknade ur SHL:s matchdata. Hela statistiken och hur allt räknas finns på [henrikb.se/hv71]({SITE}).*')
    title = f'Inför HV71–{on}' if up['home'] else f'Inför {on}–HV71'
    return title, '\n'.join(L).replace(' %', '\u00a0%')


def digest(text):
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]


def run(out, ctx, posts_path, log=print):
    ups = out['hv'].get('upcoming') or []
    if not ups:
        log('Inför: ingen kommande HV71-match')
        return
    up = ups[0]
    pid = 'hv71-infor-' + up['uuid']
    sig = [len(ctx['team_games'][ctx['hv']]), len(ctx['team_games'][up['opp_uuid']])]
    with open(posts_path, encoding='utf-8') as f:
        posts = json.load(f)
    old = next((x for x in posts if x.get('id') == pid), None)
    if old:
        auto = old.get('auto') or {}
        if auto.get('hash') != digest(old.get('text', '')):
            log('Inför: inlägget har redigerats för hand, rörs inte')
            return
        if auto.get('sig') == sig:
            log('Inför: inlägget finns redan och inget nytt har spelats')
            return
    note = None
    if old:
        last = ctx['team_games'][up['opp_uuid']][-1]
        opp_name = ctx['teams_ref'][up['opp_uuid']]['name']
        vs = ctx['teams_ref'][last['opp']]['name']
        now = dt.datetime.now(TZ)
        note = (f'Uppdaterad {now.day} {MONTHS[now.month - 1]} efter {gen(opp_name)} match mot {vs} '
                f"({last['gf']}–{last['ga']}).")
    title, text = build_text(out, ctx, up, note)
    today = dt.datetime.now(TZ).date().isoformat()
    post = {'id': pid, 'kind': 'inlagg', 'tags': ['HV71'], 'title': title,
            'date': old['date'] if old else today, 'text': text,
            'auto': {'game': up['uuid'], 'sig': sig, 'hash': digest(text)}}
    posts = [post] + [x for x in posts if x.get('id') != pid]   # nyast först vid samma datum
    posts.sort(key=lambda x: x.get('date', ''), reverse=True)
    tmp = posts_path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(json.dumps(posts, ensure_ascii=False, indent=2) + '\n')
    os.replace(tmp, posts_path)
    log(f'Inför: {"uppdaterade" if old else "skapade"} "{title}"')
