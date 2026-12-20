"""
Efter-inlägg: när en ny HV71-match har kommit in i statistiken skrivs inlägget
"Efter HV71–X 2–3". Det ersätter periodinlägget för samma match (samma id).

Bygger bara på statistiken (stats.json före och efter körningen), så inlägget blir
detsamma oavsett om det skapas av periodkollen eller av nattkörningen.
"""

import postio as P
from gr import GR, fav_level

ST_TXT = {1: ' i powerplay', 2: ' i boxplay'}
ORD = ['1:a', '2:a', '3:e', 'Övertid']


def per_of(t):
    return min(4, max(1, (t - 1) // 1200 + 1)) if t > 0 else 1


def clock(t):
    p = per_of(t)
    rel = t - (p - 1) * 1200
    return f'{rel // 60:02d}:{rel % 60:02d} i {"övertid" if p == 4 else ORD[p - 1] + " perioden"}'


def build(out, old, gi):
    hv = out['hv']
    g = hv['games'][gi]
    names = hv['names']
    ev = [e for e in hv['events'] if e[0] == gi]
    opp = g['opp']
    hs, as_ = (g['gf'], g['ga']) if g['home'] else (g['ga'], g['gf'])
    won = g['res'][0] == 'V'
    tail = ' efter övertid' if 'ÖT' in g['res'] else ' efter straffar' if 'SL' in g['res'] else ''
    where = 'hemma' if g['home'] else 'borta'
    L = []

    # inledning
    pw = g['p_win']
    if won:
        v = ('HV71 vann trots att motståndarna hade mer av chanserna.' if pw <= round(1 - GR['chanser'], 6) else
             'HV71 vann och hade också mer av chanserna.' if pw >= GR['chanser'] else 'En jämn match som HV71 vann.')
    else:
        v = ('HV71 förlorade trots att laget hade mer av chanserna.' if pw >= GR['chanser'] else
             f'{opp} hade mer av chanserna och vann.' if pw <= round(1 - GR['chanser'], 6) else 'En jämn match som HV71 förlorade.')
    L.append(f'HV71 {"vann" if won else "förlorade"} {g["gf"]}–{g["ga"]}{tail} {where} mot {opp}. {v}')
    L.append('')

    L.append('## Matchen i siffror')
    L.append(f'- **Om samma chanser spelas om:** HV71 vinner i {P.pct(pw)} av fallen.')
    L.append(f'- **Förväntade mål (xG):** HV71 {P.sv(g["xgf"])} – {opp} {P.sv(g["xga"])}')
    L.append(f'- **Skott på mål:** {g["sf"]}–{g["sa"]}')
    L.append(f'- **Skottförsök (Corsi):** {g["cf"]}–{g["ca"]}. Alla skott mot mål: på mål, utanför och blockerade.')
    s5 = 100 * g['xgf5'] / (g['xgf5'] + g['xga5']) if g['xgf5'] + g['xga5'] else None
    c5 = 100 * g['cf5'] / (g['cf5'] + g['ca5']) if g['cf5'] + g['ca5'] else None
    if s5 is not None or c5 is not None:
        parts = []
        if s5 is not None:
            parts.append(f'{P.sv(s5)} % av chanserna (xG)')
        if c5 is not None:
            parts.append(f'{P.sv(c5)} % av skottförsöken ({g["cf5"]}–{g["ca5"]})')
        L.append(f'- **5 mot 5:** HV71 hade {" och ".join(parts)}. 50 % är jämnt.')
    ppg = sum(1 for e in ev if e[2] and e[4] & 1 and e[5] == 1)
    ppga = sum(1 for e in ev if not e[2] and e[4] & 1 and e[5] == 1)
    L.append(f'- **Powerplay:** {ppg} mål på {g.get("ppo", 0)} lägen. Boxplay: {ppga} insläppta på {g.get("ppoa", 0)}.')
    L.append('')

    pre = next((u for u in (old or {}).get('hv', {}).get('upcoming', []) if u.get('uuid') == g['uuid']), None)
    if pre:
        p0 = pre['p_win']
        if fav_level(p0) < 0:
            before = f'{opp} var alltså favorit'
            after = 'HV71 vann ändå.' if won else 'Det blev förlust.'
        elif fav_level(p0) > 0:
            before = 'HV71 var alltså favorit'
            after = 'Det blev seger.' if won else 'Det blev ändå förlust.'
        else:
            before = 'Matchen var alltså jämn på förhand'
            after = 'HV71 vann.' if won else 'HV71 förlorade.'
        L.append('## Före matchen')
        L.append(f'Modellen gav HV71 {P.pct(p0)} chans att vinna. {before}. {after}')
        L.append('')

    L.append('## Perioderna')
    maxp = max([per_of(e[1]) for e in ev] + [3])
    for p in range(1, maxp + 1):
        pe = [e for e in ev if per_of(e[1]) == p]
        gf = sum(1 for e in pe if e[2] and e[4] & 1)
        ga = sum(1 for e in pe if not e[2] and e[4] & 1)
        xf = sum(e[3] for e in pe if e[2])
        xa = sum(e[3] for e in pe if not e[2])
        sf = sum(1 for e in pe if e[2] and e[4] & 2)
        sa = sum(1 for e in pe if not e[2] and e[4] & 2)
        cf = sum(1 for e in pe if e[2])
        ca = sum(1 for e in pe if not e[2])
        name = ORD[p - 1] + (' perioden' if p <= 3 else '')
        L.append(f'- **{name}:** mål {gf}–{ga}, chanser (xG) {P.sv(xf)}–{P.sv(xa)}, skott på mål {sf}–{sa}, skottförsök {cf}–{ca}')
    L.append('')

    goals = sorted([e for e in ev if e[4] & 1], key=lambda e: e[1])
    if goals:
        L.append('## Målen')
        for e in goals:
            if e[2]:
                who = names[e[8]] if e[8] >= 0 else 'HV71'
                ass = [names[k] for k in (e[9], e[10]) if k >= 0]
                extra = f' ({", ".join(ass)})' if ass else ''
                L.append(f'- {clock(e[1])} **HV71:** {who}{extra}. xG {P.sv(e[3], 2)}{ST_TXT.get(e[5], "")}'
                         + (', tom kasse' if e[4] & 8 else ''))
            else:
                L.append(f'- {clock(e[1])} **{opp}.** xG {P.sv(e[3], 2)}{ST_TXT.get(e[5], "")}'
                         + (', i tom kasse' if e[4] & 8 else ''))
        L.append('')

    # HV71:s bästa
    pl = {}
    for e in ev:
        if not e[2]:
            continue
        if e[8] >= 0:
            p = pl.setdefault(e[8], {'g': 0, 'a': 0, 'x': 0.0, 's': 0})
            p['s'] += bool(e[4] & 2)
            p['x'] += e[3]
            p['g'] += bool(e[4] & 1)
        if e[4] & 1:
            for k in (e[9], e[10]):
                if k >= 0:
                    pl.setdefault(k, {'g': 0, 'a': 0, 'x': 0.0, 's': 0})['a'] += 1
    best = sorted([kv for kv in pl.items() if kv[1]['g'] + kv[1]['a']], key=lambda kv: (-(kv[1]['g'] + kv[1]['a']), -kv[1]['x']))[:3]
    if best:
        L.append('## HV71:s bästa')
        for k, p in best:
            parts = []
            if p['g']:
                parts.append(f'{p["g"]} mål')
            if p['a']:
                parts.append(f'{p["a"]} {"assist" if p["a"] == 1 else "assists"}')
            parts.append(f'{p["s"]} skott på mål')
            parts.append(f'{P.sv(p["x"], 2)} förväntade mål')
            L.append(f'- **{names[k]}:** {", ".join(parts)}')
        L.append('')

    gk = {}
    for e in ev:
        if e[2] or e[8] < 0 or e[4] & (4 | 8 | 16):
            continue
        q = gk.setdefault(e[8], {'sa': 0, 'ga': 0, 'x': 0.0})
        q['sa'] += bool(e[4] & 2)
        q['ga'] += bool(e[4] & 1)
        q['x'] += e[3]
    if gk:
        L.append('## Målvakten')
        for k, q in gk.items():
            gs = q['x'] - q['ga']
            how = (f'{P.sv(gs)} insläppta färre än förväntat' if gs >= GR['gk_match'] else
                   f'{P.sv(-gs)} insläppta fler än förväntat' if gs <= -GR['gk_match'] else 'ungefär som förväntat')
            L.append(f'- **{names[k]}:** {q["sa"] - q["ga"]} räddningar på {q["sa"]} skott, {how} ({P.sv(q["x"])} förväntade mål).')
        L.append('')

    # vad matchen betydde
    me_new = next(r for r in out['table'] if r['hv'])
    me_old = next((r for r in (old or {}).get('table', []) if r.get('hv')), None)
    if me_old:
        def slut(r):
            return r['zones'][0] + r['zones'][1]
        L.append('## Vad matchen betydde')
        def change(a, b):
            return f'{P.pct(b)}, oförändrad' if P.pct(a) == P.pct(b) else f'från {P.pct(a)} till {P.pct(b)}'
        L.append(f'- **Chansen att nå slutspel:** {change(slut(me_old), slut(me_new))}')
        L.append(f'- **Risken för Play Out:** {change(me_old["zones"][-1], me_new["zones"][-1])}')
        L.append(f'- **Tabellen:** HV71 är {me_new["pos"]}:{"a" if me_new["pos"] in (1, 2) else "e"} med {me_new["pts"]} poäng.')
        L.append('')

    if won:
        read = ('HV71 vann och hade också mest chanser.' if pw >= GR['chanser'] else
                'Poängen är välkomna, men motståndarna hade mer chanser. HV71 vann på avslut, målvaktsspel eller marginaler.' if pw <= round(1 - GR['chanser'], 6) else
                'En seger på marginalerna. Sådana matcher kan gå åt båda hållen.')
    else:
        read = ('HV71 skapade nog för att vinna men fick inte utdelning den här gången.' if pw >= GR['chanser'] else
                f'{opp} skapade mer, och resultatet följer chanserna.' if pw <= round(1 - GR['chanser'], 6) else
                'En förlust på marginalerna. Den kunde lika gärna ha gått åt andra hållet.')
    L.append('## Så läser du det')
    L.append(read)
    L.append('')
    L.append(f'**[Hela matchen: chanserna minut för minut, skottkartan och spelarnas siffror →]({P.SITE}live/?match={g["uuid"]})**')
    L.append('')
    L.append('*Siffrorna är automatiskt framräknade ur SHL:s matchdata.*')
    title = f'Efter {P.match_title(g["home"], opp, hs, as_)}'
    return title, '\n'.join(L).replace(' %', ' %')


def run(out, old, posts_path, log=print):
    """Skriv efter-inlägg för HV71-matcher som är nya sedan förra körningen."""
    if not old:
        return
    old_ids = {g['uuid'] for g in old.get('hv', {}).get('games', [])}
    for gi, g in enumerate(out['hv']['games']):
        if g['uuid'] in old_ids:
            continue
        pid = 'hv71-match-' + g['uuid']
        existing = next((x for x in P.load(posts_path) if x.get('id') == pid), None)
        if existing and P.hand_edited(existing):
            log('Efter: inlägget har redigerats för hand, rörs inte')
            continue
        if existing and (existing.get('auto') or {}).get('stage') == 'final':
            continue
        title, text = build(out, old, gi)
        post = {'id': pid, 'kind': 'inlagg', 'tags': ['HV71'], 'title': title, 'date': g['date'], 'text': text,
                'auto': {'game': g['uuid'], 'stage': 'final', 'hash': P.digest(text)}}
        P.save(posts_path, post)
        log(f'Efter: skrev "{title}"')
