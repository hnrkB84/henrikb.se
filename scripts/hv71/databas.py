#!/usr/bin/env python3
"""
Håve-data – datorsidan /hv71/data/ (olänkad). Skriver data/hv71/databas.json: HELA SHL den här säsongen, match för match.

Anropas av build.py efter spelarsidan. Bara Pythons standardbibliotek och ingen databas – samma underlag som resten
av Håve-data: cachen (play-by-play + player-stats) och SHL:s egen säsongsstatistik.
Tidigare säsonger ligger i data/hv71/databas-<startår>.json (färdigspelade, SHL:s säsongssummor, ändras inte).

Fil (kompakt, listor i fast ordning – ordningen står också i filen under "cols"):
  teams   {kod: namn}
  games   [uuid, datum, omgång, hemma, borta, mål h, mål b, 0 ordinarie/1 övertid/2 straffar, [lagsiffror h], [lagsiffror b], [målen]]
  skaters [{pid, name, nr, pos, log: [[match, 0 hemma/1 borta, ...]], sea: {SHL:s säsongssiffror}}]
  left    [[uuid, start (UTC), hemma, borta]] – matcher kvar i grundserien
  goalies [{pid, name, nr, log: [[match, 0/1, ...]], sea: {SHL:s säsongssiffror}}]
Mål, assist och skott på mål per spelare är SHL:s officiella (player-stats). xG är modellens.
"""
import json
import os
import unicodedata

import players as P

TEAM_COLS = ['c', 'f', 's', 'xg', 'c5', 's5', 'g5', 'xg5', 'q', 'qx', 'qg', 'fow', 'fol', 'pen', 'ppn', 'ppt']
SK_COLS = ['m', 'side', 'toi', 'g', 'a', 'a1', 'c', 'sog', 'xg', 'gx', 'sx', 'hits', 'bks', 'fow', 'fol', 'pim', 'gf5', 'ga5']
GK_COLS = ['m', 'side', 'toi', 'fa', 'sa', 'ga', 'xga', 'ga5', 'xga5', 'gabp', 'xgabp']
SEASON = {   # SHL:s kategori -> {vårt namn: SHL:s kolumn}
    'players_summary': {'g': 'G', 'a': 'A', 'sog': 'SOG', 'pim': 'PIM', 'hits': 'Hits', 'bks': 'BkS'},
    'players_timeOnIce': {'gp': 'GP', 'toi': 'TOI_GP', 'pp': 'PPTOI_GP', 'bp': 'SHTOI_GP'},
    'players_extendedMetrics': {'cgp': 'GP', 'cf': 'CF', 'ca': 'CA'},
    'players_faceoff': {'ow': 'OFOW', 'ol': 'OFOL', 'dw': 'DFOW', 'dl': 'DFOL'},
    'players_powerplay': {'ppp': 'PPTP', 'ppg': 'PPG'},
}
GK_SEASON = {'goalkeepers_summary': {'gp': 'GPI', 'w': 'W', 'l': 'L', 'so': 'SO', 'ga': 'GA', 'svs': 'SVS', 'toi': 'MIP'}}
TIMES = {'toi', 'pp', 'bp'}


def norm(n):
    """Namn utan accenter och bindestreck: SHL skriver "Jakub Vrána" på ett ställe och "Jakub Vrana" på ett annat."""
    n = unicodedata.normalize('NFKD', n or '').replace('-', ' ').replace('ø', 'o').replace('Ø', 'O')
    return ' '.join(''.join(c for c in n if not unicodedata.combining(c)).lower().split())


def penalties(B):
    """Antal utvisningar per match ur domarsidans fil, så att det är samma tal överallt: {uuid: {'h': n, 'a': n}}.
    Där är även rena matchstraff med (de saknar tid i cachen). Matcher som inte finns där räknas ur händelserna."""
    try:
        with open(os.path.join(B.ROOT, 'data', 'hv71', 'domare.json'), encoding='utf-8') as f:
            d = json.load(f)
        n = [{'h': 0, 'a': 0} for _ in d['games']]
        for p in d['pens']:
            if p[3] != 'P-SHOT':
                n[p[0]]['ha'[p[1]]] += 1
        return {g[9]: n[i] for i, g in enumerate(d['games'])}
    except Exception:  # noqa: BLE001
        return {}


def team_line(B, g, att, side, pd, pens):
    """Lagets siffror i en match. Samma regler som i build.py (straffar bara i skott och xG, tom kasse inte i 5 mot 5)."""
    m = dict.fromkeys(TEAM_COLS, 0)
    for a in att:
        if a['side'] != side:
            continue
        m['c'] += 1
        m['f'] += not a['blocked']
        m['s'] += a['on_goal']
        m['xg'] += a['xg']
        if B.model_shot(a):
            m['q'] += 1
            m['qx'] += a['xg']
            m['qg'] += a['goal']
        if a['st'] == '5v5' and not a['en']:
            m['c5'] += 1
            m['s5'] += a['on_goal']
            m['g5'] += a['goal']
            m['xg5'] += a['xg']
    for r in (pd or {}).get('sk', {}).get(side) or []:
        m['fow'] += r['fow']
        m['fol'] += r['fol']
    m['pen'] = sum(1 for e in g['data']['ev'] if e['k'] == 'P' and e['s'] == side and (e['mi'] or e['dm'] or e['ma'] or e['be'] or e['mp']))
    if g['uuid'] in pens:
        m['pen'] = pens[g['uuid']][side]
    m['ppn'], m['ppt'] = g['pp_opps'][side], g['pp_time'][side]      # powerplay ur utvisningarna (bara för urval av matcher)
    return [round(m[k], 3) if isinstance(m[k], float) else int(m[k]) for k in TEAM_COLS]


def goals(ev):
    """Målen i matchen, utan straffläggning: [period, sekund, 0/1 hemma/borta, skytt, assist 1, assist 2, spelläge, tom kasse]."""
    out = []
    for e in ev:
        if e['k'] == 'G' and 1 <= e['p'] <= 4:
            a = [str(x[0]) if x and x[0] else '' for x in (e.get('as') or [])][:2]
            out.append([e['p'], e['t'], 0 if e['s'] == 'h' else 1, str(e.get('pid') or ''), *(a + ['', ''])[:2], e.get('gs') or '', int(bool(e.get('en')))])
    return sorted(out)


def gk_split(att, side):
    """Målvakternas mål och förväntade mål i 5 mot 5 och boxplay. Samma skott som gsax på målvaktssidan (build.py)."""
    out = {}
    for a in att:
        if a['side'] == side or a['en'] or a['blocked'] or a['ps'] or not a['gk'] or a['gk'][0] == '?':
            continue
        i = 0 if a['st'] == '5v5' else 2 if a['st'] == 'PP' else None     # skyttens powerplay = målvaktens boxplay
        if i is not None:
            x = out.setdefault(str(a['gk'][0]), [0, 0.0, 0, 0.0])
            x[i] += int(a['goal'])
            x[i + 1] += a['xg']
    return out


def shots(B, league, path, log):
    """data/hv71/skott.json: varje skottförsök i SHL i år, till Skott och Powerplay/boxplay på datorsidan.
    s: [match, 0/1 hemma/borta, skytt (index i p, -1 okänd), målvakt (index i k, -1 ingen/okänd), x dm, y dm, xG i tusendelar,
        flaggor (1 mål, 2 på mål, 4 blockerat, 8 tom kasse, 16 straff, 32 retur), spelläge (0 5v5, 1 PP, 2 BP, 3 annat), sekund i matchen]
    Skott utan position är inte med (antalet står i 'utan')."""
    ps, ks, out, miss = [], [], [], 0
    pi, ki = {}, {}

    def ix(lst, d, v):
        if v not in d:
            d[v] = len(lst)
            lst.append(v)
        return d[v]
    for gi, item in enumerate(league):
        for a in item['att']:
            if not a['has_loc']:
                miss += 1
                continue
            gk = a['gk'][0] if a['gk'] and a['gk'][0] != '?' and not a['en'] else None
            fl = (int(a['goal']) | 2 * int(a['on_goal']) | 4 * int(a['blocked']) | 8 * int(a['en']) | 16 * int(a['ps']) | 32 * int(a['reb']))
            out.append([gi, 0 if a['side'] == 'h' else 1, ix(ps, pi, str(a['pid'])) if a['pid'] else -1, ix(ks, ki, str(gk)) if gk else -1,
                        round(a['x'] * 10), round(a['y'] * 10), round(1000 * a['xg']), fl, {'5v5': 0, 'PP': 1, 'SH': 2}.get(a['st'], 3), a['T']])
    res = {'p': ps, 'k': ks, 'utan': miss, 'zones': [z['name'] for z in B.ZONES], 's': out}
    try:
        with open(path, encoding='utf-8') as f:
            if json.load(f) == res:
                return
    except Exception:  # noqa: BLE001
        pass
    B.save_json(path, res)
    log(f'Datorsidan: {len(out)} skott ({miss} utan position)')


def team_faceoffs(B, log):
    """SHL:s egna tekningar per lag och zon: {lagkod: [vunna, förlorade, off vunna, off förl, def vunna, def förl]}."""
    try:
        ssgt = B.get('/sports-v2/season-series-game-types-filter').get('ssgtUuid')
        rows = (B.get('/statistics-v2/stats-info/teams_faceoff', {'ssgtUuid': ssgt, 'count': 100}) or [{}])[0].get('stats') or []
        out = {r['info']['teamCode']: [P.num(r.get(k)) for k in ('FOW', 'FOL', 'OFOW', 'OFOL', 'DFOW', 'DFOL')] for r in rows}
        return out or None
    except Exception as e:  # noqa: BLE001
        log('  datorsidan: SHL:s tekningar per zon saknas:', type(e).__name__, e)
        return None


def season_stats(B, skaters, log, cats=SEASON):
    """SHL:s egna säsongssiffror per spelare. Kopplas på namn; har SHL delat upp en spelare på två rader väljs den
    rad vars antal matcher stämmer med matchloggen (annars den med flest matcher). None om SHL inte svarar."""
    try:
        ssgt = B.get('/sports-v2/season-series-game-types-filter').get('ssgtUuid')
        out = {}
        for cat, cols in cats.items():
            d = B.get(f'/statistics-v2/stats-info/{cat}', {'ssgtUuid': ssgt, 'count': 1000})
            rows = (d or [{}])[0].get('stats') or []
            if not rows:
                raise ValueError(cat + ' är tom')
            by = {}
            for r in rows:
                by.setdefault(norm((r.get('info') or {}).get('fullName')), []).append(r)
            for s in skaters:
                cand = by.get(norm(s['name']))
                if not cand:        # extra förnamn på ena stället ("Mathias Emilio Pettersen" / "Emilio Pettersen")
                    me = set(norm(s['name']).split())
                    hits = [k for k in by if len(k.split()) > 1 and (set(k.split()) < me or me < set(k.split()))]
                    if len(hits) != 1:
                        continue
                    cand = by[hits[0]]
                gp = len(s['log'])
                gk = 'GPI' if cat.startswith('goal') else 'GP'
                r = max(cand, key=lambda x: (P.num(x.get(gk)) == gp, P.num(x.get(gk))))
                o = out.setdefault(s['pid'], {})
                for k, c in cols.items():
                    o[k] = P.toi_sec(r.get(c)) if k in TIMES else P.num(r.get(c))
        return out
    except Exception as e:  # noqa: BLE001
        log('  datorsidan: SHL:s säsongssiffror saknas:', type(e).__name__, e)
        return None


def run(B, ctx, out, log):
    path = os.path.join(B.ROOT, 'data', 'hv71', 'databas.json')
    try:
        with open(path, encoding='utf-8') as f:
            old = json.load(f)
    except Exception:  # noqa: BLE001
        old = {}
    teams = {t['code']: t['name'] for t in ctx['teams_ref'].values()}
    games, sk, gk, missing = [], {}, {}, 0
    pens = penalties(B)
    for item in ctx['league']:
        g, att = item['g'], item['att']
        try:
            pd = P.fetch_game(B, ctx['season_code'], g['uuid'], g['start'], log)
        except Exception as e:  # noqa: BLE001
            log('  datorsidan: spelardata saknas', g['uuid'], e)
            pd = None
        missing += pd is None
        gi = len(games)
        games.append([g['uuid'], g['start'][:10], g.get('round'), g['home']['code'], g['away']['code'], g['hs'], g['as'],
                      2 if g['so'] else 1 if g['ot'] else 0,
                      team_line(B, g, att, 'h', pd, pens), team_line(B, g, att, 'a', pd, pens), goals(g['data']['ev'])])
        if not pd:
            continue
        for si, side in enumerate('ha'):
            per, onice, _t5, gstat, gtoi, _chk = P.game_parts(g, att, pd, side)
            for r in pd['sk'].get(side) or []:
                if r['pos'] == 'GK' or r['toi'] <= 0:
                    continue
                s = sk.setdefault(r['pid'], {'pid': r['pid'], 'name': '', 'nr': 0, 'pos': {}, 'log': []})
                s['name'] = r['name'] or s['name']
                s['nr'] = r['nr'] or s['nr']
                s['pos'][r['pos']] = s['pos'].get(r['pos'], 0) + 1
                p = per.get(r['pid']) or P.blank_shooter()
                o = onice.get(r['pid'], [0, 0, 0, 0])
                s['log'].append([gi, si, r['toi'], r['g'], r['a'], p['a1'], p['c'], r['sog'], round(p['ixg'], 3), p['gx'],
                                 round(sum(p['xs']), 3), r['hits'], r['bks'], r['fow'], r['fol'], r['pim'], o[2], o[3]])
            split = gk_split(att, side)
            info = {x['pid']: x for x in pd['gk'].get(side) or []}
            for pid in sorted(set(gtoi) | set(gstat)):
                x = gstat.get(pid, {'fa': 0, 'sa': 0, 'ga': 0, 'xga': 0.0})
                t = gtoi.get(pid, 0)
                if t <= 0 and not x['fa']:
                    continue
                i = info.get(pid, {})
                k = gk.setdefault(pid, {'pid': pid, 'name': '', 'nr': 0, 'log': []})
                k['name'] = i.get('name') or k['name'] or next((a['gk'][1] for a in att if a['gk'] and str(a['gk'][0]) == pid), '')
                k['nr'] = i.get('nr') or k['nr']
                k['log'].append([gi, si, t, x['fa'], x['sa'], x['ga'], round(x['xga'], 3),
                                 *(round(v, 3) if isinstance(v, float) else v for v in split.get(pid, [0, 0.0, 0, 0.0]))])
    skaters = sorted(sk.values(), key=lambda s: (-len(s['log']), s['name']))
    for s in skaters:
        s['pos'] = P.grp_of(s['pos'])[0]
    sea = season_stats(B, skaters, log)
    if sea is None:      # SHL svarade inte: behåll förra körningens siffror hellre än att tömma kolumnerna
        sea = {s['pid']: s['sea'] for s in old.get('skaters', []) if s.get('sea')}
    for s in skaters:
        if s['pid'] in sea:
            s['sea'] = sea[s['pid']]
    goalies = sorted(gk.values(), key=lambda k: (-len(k['log']), k['name']))
    gsea = season_stats(B, goalies, log, GK_SEASON)
    if gsea is None:
        gsea = {k['pid']: k['sea'] for k in old.get('goalies', []) if k.get('sea')}
    for k in goalies:
        if k['pid'] in gsea:
            k['sea'] = gsea[k['pid']]
    special = {}
    for u, t in ctx['T'].items():       # SHL:s egna powerplay-/boxplaytal (shl_special i build.py)
        special[ctx['teams_ref'][u]['code']] = [int(t[k]) for k in ('ppg', 'ppo', 'ppga', 'ppoa')]
    # Speltid i powerplay och boxplay, bara när den är SHL:s egen (annars räknar sidan på utvisningarna)
    if (out.get('special') or {}).get('shl'):
        for t in out['shotzones']['pp']:
            if t['code'] in special:
                special[t['code']] += [int(t['for']['t']), int(t['ag']['t'])]
    try:
        shots(B, ctx['league'], os.path.join(B.ROOT, 'data', 'hv71', 'skott.json'), log)
    except Exception as e:  # noqa: BLE001
        log('Datorsidan: skotten kunde inte sparas:', type(e).__name__, e)
    res = {'season': out['season'], 'code': int(ctx['season_code']), 'hv': B.CONFIG['team_code'], 'missing': missing,
           'cols': {'team': TEAM_COLS, 'sk': SK_COLS, 'gk': GK_COLS},
           'teams': teams, 'left': ctx.get('left') or [], 'special': special, 'fo': team_faceoffs(B, log) or old.get('fo') or {}, 'games': games, 'skaters': skaters,
           'goalies': goalies}
    if {k: v for k, v in old.items() if k != 'updated'} == json.loads(json.dumps(res)):
        log('Datorsidan: inga förändringar.')
        return
    res['updated'] = out['updated']
    B.save_json(path, res)
    log(f'Datorsidan: {len(games)} matcher, {len(skaters)} utespelare, {len(gk)} målvakter ({missing} matcher utan spelardata)')
