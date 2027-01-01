"""
"Det stack ut": högst tre saker som var ovanliga i en HV71-match.

Varje mått jämförs med HV71:s matcher FRAM TILL OCH MED matchen, så att texten för en gammal match
inte ändras i efterhand. Gränserna (ut_*) ligger i hv71/granser.js. Inget värderas: bara siffran och
var den hamnar bland HV71:s matcher. Sticker inget ut blir listan tom.
Resultat per match: [[siffra, rubrik, förklaring, period eller 0], ...] -> games[i]['ut'] i stats.json.
"""
from statistics import mean, pstdev

import postio as P
from gr import GR

GOAL, BLK, EN, PS = 1, 4, 8, 16
PER = ['första', 'andra', 'tredje']


def share(a, b):
    return a / (a + b) if a + b else None


def metrics(g, ev):
    """{nyckel: (grupp, värde, siffra, rubrik, vad siffran är (bestämd form), enhet för jämförelsen)}"""
    m = {}
    for p in range(3):
        pe = [e for e in ev if p * 1200 < max(e[1], 1) <= (p + 1) * 1200]
        cf, ca = sum(1 for e in pe if e[2]), sum(1 for e in pe if not e[2])
        xf, xa = sum(e[3] for e in pe if e[2]), sum(e[3] for e in pe if not e[2])
        s = share(cf, ca)
        if s is not None:
            m[f'cf{p}'] = (f'p{p}', s, f'{cf}–{ca}', f'skottförsök i {PER[p]} perioden', 'andel', f'i en {PER[p]} period')
        s = share(xf, xa)
        if s is not None:
            m[f'xg{p}'] = (f'p{p}', s, P.pct(s), f'av chanserna i {PER[p]} perioden', 'andel', f'i en {PER[p]} period')
    s = share(g['cf5'], g['ca5'])
    if s is not None:
        m['cf5'] = ('spel', s, f'{g["cf5"]}–{g["ca5"]}', 'skottförsök i 5 mot 5', 'andel', '')
    s = share(g['xgf5'], g['xga5'])
    if s is not None:
        m['xg5'] = ('spel', s, P.pct(s), 'av chanserna i 5 mot 5', 'andel', '')
    m['xgf'] = ('fram', g['xgf'], P.sv(g['xgf']), 'förväntade mål framåt', 'siffra', '')
    m['xga'] = ('bak', g['xga'], P.sv(g['xga']), 'förväntade mål bakåt', 'siffra', '')
    m['sf'] = ('fram', g['sf'], str(g['sf']), 'skott på mål', 'siffra', '')
    m['sa'] = ('bak', g['sa'], str(g['sa']), 'skott på mål emot', 'siffra', '')
    return m


def placing(vals):
    """Högsta/lägsta bland HV71:s matcher hittills. None om matchen inte är bland de två yttersta."""
    v = vals[-1]
    over, under = sum(x > v + 1e-9 for x in vals), sum(x < v - 1e-9 for x in vals)
    if sum(abs(x - v) < 1e-9 for x in vals) > 1:      # delad plats: inget att lyfta
        return None
    if over < 2:
        return ('högsta', 'näst högsta')[over]
    if under < 2:
        return ('lägsta', 'näst lägsta')[under]
    return None


def scorers(ev, names):
    """Poängen samlad på få spelare: tre spelare står för minst ut_trio av lagets poäng (minst ut_poang poäng)."""
    pts = {}
    for e in ev:
        if e[2] and e[4] & GOAL:
            for k, i in ((e[8], 0), (e[9], 1), (e[10], 1)):
                if k >= 0:
                    pts.setdefault(k, [0, 0])[i] += 1
    tot = sum(a + b for a, b in pts.values())
    top = sorted(pts.items(), key=lambda kv: (-sum(kv[1]), -kv[1][0]))
    if tot < GR['ut_poang'] or len(top) < 3:
        return None
    n3 = sum(sum(v) for _, v in top[:3])
    if n3 / tot < GR['ut_trio'] or (len(top) > 3 and sum(top[3][1]) == sum(top[2][1])):
        return None
    who = ', '.join(f'{names[k].split(" ", 1)[-1]} {v[0]}+{v[1]}' for k, v in top[:3])
    return [f'{n3} av {tot}', 'poäng gjordes av tre spelare', who, 0]


def add(hv):
    """Lägger till 'ut' på varje HV71-match."""
    by = {}
    for e in hv['events']:
        if not e[4] & (EN | PS):
            by.setdefault(e[0], []).append(e)
    hist = {}
    for gi, g in enumerate(hv['games']):
        ev = by.get(gi, [])
        cand = []
        for k, (grp, v, big, head, what, where) in metrics(g, ev).items():
            h = hist.setdefault(k, [])
            h.append(v)
            if len(h) < GR['ut_matcher']:
                continue
            sd = pstdev(h)
            z = abs(v - mean(h)) / sd if sd else 0
            pl = placing(h)
            if pl and z >= GR['ut_avvik']:
                cand.append((z, grp, [big, head, f'HV71:s {pl} {what}{" " + where if where else ""} på {len(h)} matcher', int(k[2]) + 1 if grp[1:].isdigit() else 0]))
        out, used = [], set()
        for z, grp, row in sorted(cand, key=lambda c: -c[0]):
            if grp not in used:
                used.add(grp)
                out.append(row)
        sc = scorers([e for e in hv['events'] if e[0] == gi], hv['names'])
        out = out[:GR['ut_max'] - (1 if sc else 0)] + ([sc] if sc else [])
        g['ut'] = out
