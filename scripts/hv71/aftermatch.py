"""
Efter-inlägg: när en ny HV71-match har kommit in i statistiken skrivs inlägget
"Efter HV71–X 2–3". Det ersätter periodinlägget för samma match (samma id).

Bygger bara på statistiken (stats.json före och efter körningen), så inlägget blir
detsamma oavsett om det skapas av periodkollen eller av nattkörningen.
"""

import postio as P
from gr import GR



def build(out, old, gi):
    hv = out['hv']
    g = hv['games'][gi]
    opp = g['opp']
    hs, as_ = (g['gf'], g['ga']) if g['home'] else (g['ga'], g['gf'])
    won = g['res'][0] == 'V'
    tail = ' efter övertid' if 'ÖT' in g['res'] else ' efter straffar' if 'SL' in g['res'] else ''
    where = 'hemma' if g['home'] else 'borta'
    L = []

    # inledning
    pw = g['p_win']
    if won:
        v = (f'{opp} hade ändå mer av chanserna.' if pw <= round(1 - GR['chanser'], 6) else
             'HV71 hade också mer av chanserna.' if pw >= GR['chanser'] else 'Chanserna var jämna.')
    else:
        v = ('HV71 hade ändå mer av chanserna.' if pw >= GR['chanser'] else
             f'{opp} hade också mer av chanserna.' if pw <= round(1 - GR['chanser'], 6) else 'Chanserna var jämna.')
    L.append(f'HV71 {"vann" if won else "förlorade"} {g["gf"]}–{g["ga"]}{tail} {where} mot {opp}. {v}')
    L.append('')

    for big, head, sub, *_ in g.get('ut') or []:
        L.append(f'- **{big}** {head}. {sub}.')
    if g.get('ut'):
        L.insert(2, '## Det stack ut')
        L.append('')

    # tabellen och vad matchen betydde
    me_new = next(r for r in out['table'] if r['hv'])
    me_old = next((r for r in (old or {}).get('table', []) if r.get('hv')), None)
    tab = f'HV71 är {me_new["pos"]}:{"a" if me_new["pos"] in (1, 2) else "e"} med {me_new["pts"]} poäng.'
    if me_old:
        a, b = (P.pct(r['zones'][0] + r['zones'][1]) for r in (me_old, me_new))
        tab += (f' Chansen att nå slutspel är oförändrad, {b}, enligt min modell.' if a == b else
                f' Chansen att nå slutspel gick från {a} till {b}, enligt min modell.')
    L.append(tab)
    L.append('')
    L.append(f'**[Hela matchen: perioderna, målen, skotten och spelarnas istid →]({P.SITE}live/?match={g["uuid"]})**')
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
