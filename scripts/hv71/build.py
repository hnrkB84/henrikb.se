#!/usr/bin/env python3
"""
HV71 i siffror – bygger data/hv71/stats.json åt henrikb.se/hv71/.

Körs automatiskt av GitHub Actions (.github/workflows/hv71-stats.yml).
Bara Pythons standardbibliotek, inga paket att installera.

Källa: SHL:s öppna webb-API (www.shl.se/api), samma data som shl.se själv visar.
  - sports-v2/season-series-game-types-filter  säsonger, serier, speltyper
  - sports-v2/game-schedule                    alla matcher och resultat
  - gameday/play-by-play/{match}               varje skott med koordinat, mål, utvisningar, målvakter
  - gameday/post-game-data/team-stats/{match}  officiella skott och powerplay per match

Vad som räknas (allt förklaras också på sidan under "Så räknar vi"):
  1. xG-modell: logistisk regression på avstånd, vinkel, retur och spelläge,
     tränad på de två senaste hela grundserierna och utvärderad på den här säsongen
     (det modellen aldrig sett). Log loss, AUC och kalibrering redovisas.
  2. Lagmått: Corsi, Fenwick, xG-andel, skott- och räddningsprocent, PDO (5 mot 5 och totalt).
  3. Lagstyrka: Poissonmodell (attack/försvar/hemmafördel) med Bayesiansk krympning,
     skattad på 50 % mål och 50 % xG.
  4. Prognos: Monte Carlo-simulering av resten av grundserien, med osäkerheten i lagstyrkan.
  5. HV71: matchlogg med rättvis vinstchans (xG), form, spelare, målvakter (GSAx), skottkarta.
"""
import datetime as dt
import gzip
import hashlib
import json
import math
import os
import random
import sys
import time
import urllib.parse
import urllib.request

from referees import OFF as OFFENCE   # utvisningarnas riktiga (engelska) namn, samma lista som domarsidan

# ===================== CONFIG =====================
CONFIG = {
    'team_code': 'HV71',
    'api': 'https://www.shl.se/api',
    'out_file': 'data/hv71/stats.json',
    'cache_dir': 'data/hv71/cache',       # sparade matcher, hämtas bara en gång
    'train_seasons': 2,                     # antal hela tidigare säsonger som xG-modellen tränas på
    'sims': 10000,                          # antal simulerade säsonger
    'prior_sd': 0.15,                       # hur mycket lagstyrkan krymps mot ligasnittet
    'goal_weight': 0.5,                     # lagstyrka: andel mål (resten xG)
    'rebound_sec': 3,
    'min_shots_current': 3000,              # färre skott än så i år: använd tidigare säsongers modell
    'folds': 20,                            # korsvalidering: antal grupper, varje match har en fast grupp (fold)
    'rolling': 10,                          # glidande fönster för formkurvan (matcher)
    'refetch_hours': 36,                    # nyss spelade matcher hämtas om (SHL rättar ibland i efterhand)
    'sleep': 0.25,                          # paus mellan anrop, var snäll mot shl.se
    'seed': 71,
    # Tabellzoner för grundserien (plats från, till, namn)
    'zones': [[1, 6, 'Kvartsfinal'], [7, 10, 'Play in'], [11, 12, 'Klara'], [13, 14, 'Play Out']],
}
# ==================================================

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
UA = 'henrikb.se HV71-statistik (+https://henrikb.se/hv71/)'


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- hämtning

def get(path, params=None, tries=4):
    url = CONFIG['api'] + path
    if params:
        url += '?' + urllib.parse.urlencode(params)
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={
                'User-Agent': UA, 'Accept': 'application/json', 'Accept-Encoding': 'gzip'})
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                if r.headers.get('Content-Encoding') == 'gzip':
                    raw = gzip.decompress(raw)
            time.sleep(CONFIG['sleep'])
            txt = raw.decode('utf-8').strip()
            return json.loads(txt) if txt else None
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(2 * (i + 1))
    raise RuntimeError(f'Kunde inte hämta {url}: {last}')


def tr(names, lang='sv'):
    for n in names or []:
        if n.get('language') == lang:
            return n.get('translation')
    return (names or [{}])[0].get('translation')


def seasons_info():
    f = get('/sports-v2/season-series-game-types-filter')
    series = next(s['uuid'] for s in f['series'] if s.get('code') == 'SHL')
    regular = next(g['uuid'] for g in f['gameType'] if g.get('code') == 'regular')
    seasons = sorted(f['season'], key=lambda s: int(s['code']), reverse=True)
    current = f.get('defaultSsgtFilter', {}).get('season') or seasons[0]['uuid']
    idx = next(i for i, s in enumerate(seasons) if s['uuid'] == current)
    pick = seasons[idx:idx + 1 + CONFIG['train_seasons']]
    return series, regular, [{'uuid': s['uuid'], 'code': s['code'], 'label': tr(s['names'])} for s in pick]


def schedule(season, series, regular):
    d = get('/sports-v2/game-schedule', {'seasonUuid': season, 'seriesUuid': series,
                                         'gameTypeUuid': regular, 'gamePlace': 'all', 'played': 'all'})
    out = []
    for g in (d or {}).get('gameInfo', []):
        h, a = g['homeTeamInfo'], g['awayTeamInfo']
        out.append({
            'uuid': g['uuid'], 'start': g.get('rawStartDateTime'), 'state': g.get('state'),
            'ot': bool(g.get('overtime')), 'so': bool(g.get('shootout')), 'round': g.get('roundNumber'),
            'home': team_ref(h), 'away': team_ref(a),
            'hs': h.get('score'), 'as': a.get('score'),
            'hwin': h.get('status') == 'WIN',
        })
    return out


def team_ref(t):
    n = t.get('names') or {}
    nm = (n.get('shortSite') or n.get('short') or n.get('long') or '').strip()
    if nm.endswith(' Herr'):
        nm = nm[:-5]
    return {'uuid': t['uuid'], 'code': t.get('code') or n.get('code'),
            'name': nm,
            'long': (n.get('long') or '').strip()}


def clock(s):
    try:
        m, sec = str(s or '0:0').split(':')[:2]
        return int(m) * 60 + int(float(sec))
    except ValueError:
        return 0


def period(p):
    try:
        return int(p)
    except (TypeError, ValueError):
        return {'OT': 4, 'SO': 5, 'PS': 5}.get(str(p).upper(), 0)


def compact_pbp(events):
    """Behåll bara det som behövs, så cachen blir liten."""
    out = []
    for e in events or []:
        t = e.get('type')
        per = period(e.get('period'))
        place = (e.get('eventTeam') or {}).get('place')
        side = 'h' if place == 'home' else 'a' if place == 'away' else None
        if t in ('shot', 'goal') and side:
            p = e.get('player') or {}
            r = {'k': 'G' if t == 'goal' else 'S', 'p': per, 't': clock(e.get('time')), 's': side,
                 'x': e.get('locationX'), 'y': e.get('locationY'), 'sec': e.get('goalSection'),
                 'ps': bool(e.get('isPenaltyShot')),
                 'pid': p.get('playerId'), 'pn': f"{p.get('firstName', '')} {p.get('familyName', '')}".strip()}
            if t == 'goal':
                r['en'] = bool(e.get('isEmptyNetGoal'))
                r['gs'] = e.get('goalStatus')
                ass = e.get('assists') or {}
                r['as'] = [[a.get('playerId'), f"{a.get('firstName', '')} {a.get('familyName', '')}".strip()]
                           for a in (ass.get('first'), ass.get('second')) if a]
            out.append(r)
        elif t == 'penalty' and side:
            v = e.get('variant') or {}
            num = lambda k: int(float(v.get(k) or 0))  # noqa: E731
            pl = e.get('player') or {}
            out.append({'k': 'P', 'p': per, 't': clock(e.get('time')), 's': side,
                        'mi': num('minorTime'), 'dm': num('doubleMinorTime'), 'ma': num('majorTime'),
                        'be': num('benchTime'), 'mp': num('mPTime'),
                        'pid': pl.get('playerId'), 'pn': f"{pl.get('firstName', '')} {pl.get('familyName', '')}".strip(),
                        'off': e.get('offence') or '', 'desc': (v.get('description') or '').strip()})
        elif t == 'goalkeeper' and side:
            p = e.get('player') or {}
            out.append({'k': 'K', 'p': per, 't': clock(e.get('time')), 's': side, 'in': bool(e.get('isEntering')),
                        'pid': p.get('playerId'), 'pn': f"{p.get('firstName', '')} {p.get('familyName', '')}".strip()})
    return out


def compact_teamstats(d):
    out = {}
    try:
        for row in d.get('stats', []):
            for side, key in (('h', 'homeTeam'), ('a', 'awayTeam')):
                x = row[key]
                for part in ('left', 'right'):
                    p = x.get(part) or {}
                    if p.get('type') in ('G', 'SOG', 'PPG', 'PPOpp', 'PIM'):
                        out.setdefault(side, {})[p['type']] = p.get('value')
    except Exception:  # noqa: BLE001
        return None
    return out or None


def check_score(g):
    """SHL:s spelschema kan hänga efter en stund efter slutsignalen (resultat 0–0, ingen vinnare).
    Då räknas resultatet ur målen i play-by-play i stället. Straffläggning: vinnaren får ett mål."""
    ev = (g.get('data') or {}).get('ev') or []
    reg = [e for e in ev if e.get('k') == 'G' and 1 <= period(e.get('p')) <= 4]
    hg = sum(1 for e in reg if e['s'] == 'h')
    ag = len(reg) - hg
    if (g.get('hs') or 0) + (g.get('as') or 0) >= hg + ag and g.get('hs') is not None:
        return
    so = False
    if hg == ag:
        sh = [e for e in ev if e.get('k') == 'G' and period(e.get('p')) >= 5]
        sh_h = sum(1 for e in sh if e['s'] == 'h')
        if not sh or sh_h * 2 == len(sh):
            log('  resultatet saknas hos SHL och går inte att räkna ut', g['uuid'])
            return
        so = True
        if sh_h * 2 > len(sh):
            hg += 1
        else:
            ag += 1
    log(f"  SHL:s schema saknar resultat för {g['uuid']}, räknat ur målen: {hg}–{ag}")
    g['hs'], g['as'] = hg, ag
    g['hwin'] = hg > ag
    g['so'] = so
    g['ot'] = so or any(period(e.get('p')) == 4 for e in reg)


def write_goalies(out, goalies_all, net, hv, path):
    """Alla målvakter i SHL den här säsongen: räddningar, xG +/− (totalt, 5 mot 5, boxplay) och var i kassen."""
    names = {r['uuid']: r['name'] for r in out['table']}
    rows = []
    for team, gks in goalies_all.items():
        for pid, g in gks.items():
            if not g['sa']:
                continue
            st = g.get('st', {})
            nt = net['gk'].get(pid)
            rows.append({'pid': pid, 'name': g['name'], 'team': names.get(team, ''), 'tid': team, 'hv': team == hv,
                         'gp': len(g['games']), 'sa': g['sa'], 'ga': g['ga'],
                         'svp': r(100 * (g['sa'] - g['ga']) / g['sa'], 1), 'gsax': r(g['xga'] - g['ga'], 1),
                         'gsax5': r(st['5v5'][1] - st['5v5'][0], 1) if '5v5' in st else None,
                         'gsaxbp': r(st['bp'][1] - st['bp'][0], 1) if 'bp' in st else None,
                         'net': {'n': nt['n'], 'x': nt['x']} if nt else None})
    rows.sort(key=lambda x: -x['gp'])
    up = (out['hv'].get('upcoming') or [None])[0]
    data = {'season': out['season'], 'rows': rows, 'net_league': net['league'],
            'next': {'tid': up['opp_uuid'], 'opp': up['opp'], 'iso': up['iso'], 'home': up['home']} if up else None}
    try:
        with open(path, encoding='utf-8') as f:
            old = json.load(f)
        if {k: v for k, v in old.items() if k != 'updated'} == json.loads(json.dumps(data)):
            return
    except Exception:  # noqa: BLE001
        pass
    data['updated'] = out['updated']
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    log(f'Målvaktssidan: {len(rows)} målvakter')


def load_games(season, games, with_teamstats):
    """Hämtar play-by-play för spelade matcher; sparade matcher läses från cachen."""
    cdir = os.path.join(ROOT, CONFIG['cache_dir'], season['code'])
    os.makedirs(cdir, exist_ok=True)
    now = dt.datetime.now(dt.timezone.utc)
    fetched = 0
    for g in games:
        if g['state'] != 'post-game':
            continue
        path = os.path.join(cdir, g['uuid'] + '.json')
        recent = False
        try:
            recent = (now - dt.datetime.fromisoformat(g['start'].replace('Z', '+00:00'))).total_seconds() \
                < CONFIG['refetch_hours'] * 3600
        except Exception:  # noqa: BLE001
            pass
        data = None
        if os.path.exists(path) and not recent:
            with open(path, encoding='utf-8') as f:
                data = json.load(f)
            if with_teamstats and 'ts' not in data:
                data['ts'] = compact_teamstats(get(f'/gameday/post-game-data/team-stats/{g["uuid"]}') or {})
                save_json(path, data, compact=True)
        else:
            ev = compact_pbp(get(f'/gameday/play-by-play/{g["uuid"]}'))
            if not ev:
                log('  tom play-by-play', g['uuid'])
                continue
            data = {'ev': ev}
            if with_teamstats:
                try:
                    data['ts'] = compact_teamstats(get(f'/gameday/post-game-data/team-stats/{g["uuid"]}') or {})
                except Exception as e:  # noqa: BLE001
                    log('  team-stats saknas', g['uuid'], e)
                    data['ts'] = None
            save_json(path, data, compact=True)
            fetched += 1
        g['data'] = data
        check_score(g)
    log(f'  {season["label"]}: {sum(1 for g in games if g.get("data"))} matcher med data ({fetched} nyhämtade)')
    return games


def save_json(path, obj, compact=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        if compact:
            json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
        else:
            json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)


# ---------------------------------------------------------------- spelläge, målvakter, skott

def game_time(p, t):
    return (p - 1) * 1200 + t


SKIPPED = []


def attempts_safe(g):
    try:
        return build_attempts(g)
    except Exception as e:  # noqa: BLE001
        SKIPPED.append(g['uuid'])
        log('  hoppar över match', g['uuid'], type(e).__name__, e)
        return None


def build_attempts(g):
    """Gör om en matchs händelser till en lista skottförsök med spelläge, retur och målvakt."""
    ev = g['data']['ev']
    for e in ev:
        e['p'] = period(e['p'])
        e['T'] = game_time(e['p'], e['t'])

    # Utvisningar -> intervall. Lika många samtidiga utvisningar på båda lagen tar ut varandra.
    pens = {'h': [], 'a': []}
    by_time = {}
    for e in ev:
        if e['k'] != 'P':
            continue
        segs = []                     # [sort, längd, start efter (s)]
        mi = e['mi'] or e['be']
        if mi:
            segs.append(['mi', mi * 60, 0])
        if e['dm']:
            segs += [['mi', 120, 0], ['mi', 120, 120]]   # dubbel utvisning = två efter varandra
        if e['ma'] or e['mp']:
            segs.append(['ma', 300, 0])
        for sg in segs:
            by_time.setdefault(e['T'], {'h': [], 'a': []})[e['s']].append(sg)
    for T, sides in by_time.items():
        for kind in ('mi', 'ma'):
            hs = [s for s in sides['h'] if s[0] == kind and s[2] == 0]
            as_ = [s for s in sides['a'] if s[0] == kind and s[2] == 0]
            n = min(len(hs), len(as_))
            for s in hs[:n]:
                sides['h'].remove(s)
            for s in as_[:n]:
                sides['a'].remove(s)
        for side in ('h', 'a'):
            for kind, length, off in sides[side]:
                pens[side].append({'kind': kind, 'start': T + off, 'end': T + off + length})

    def active(side, T):
        return [p for p in pens[side] if p['start'] < T < p['end']]

    # SHL kan registrera att målvakten lämnat isen fast han står kvar (HV71–Växjö 21 nov 2026: "ut" 0:00 i tredje,
    # sedan 13 räddningar). Räddas skott efteråt var målvakten kvar: flytta "ut" till den sista räddningen.
    for side in ('h', 'a'):
        ks = sorted([e for e in ev if e['k'] == 'K' and e['s'] == side], key=lambda e: (e['T'], e['in']))
        for i, k in enumerate(ks):
            if k['in']:
                continue
            nxt = next((q['T'] for q in ks[i + 1:] if q['in']), float('inf'))
            saved = [e['T'] for e in ev if e['k'] == 'S' and e['s'] != side and e['p'] < 5 and k['T'] < e['T'] < nxt
                     and isinstance(e.get('sec'), int) and e['sec'] >= 1]
            if saved:
                k['T'] = max(saved)

    # Målvakter: vem står i mål vid en viss tidpunkt (None = tom kasse)
    gks = {'h': [], 'a': []}
    for e in ev:
        if e['k'] == 'K':
            gks[e['s']].append((e['T'], 1 if e['in'] else 0, e['pid'], e['pn']))
    for s in gks:
        gks[s].sort()

    def goalie(side, T):
        cur, known = None, False
        for t0, entering, pid, pn in gks[side]:
            if t0 > T:
                break
            # SHL registrerar att målvakten lämnar isen på samma sekund som ett avgörande mål i övertid
            # (matchen är slut) eller när målvakten byts direkt efter ett mål. Det är en följd av skottet,
            # inte tom kasse – så ett utgående byte på samma sekund räknas efter skottet.
            if t0 == T and not entering:
                continue
            known = True
            cur = (pid, pn) if entering else None
        return cur if known else ('?', 'Okänd')

    shots = sorted([e for e in ev if e['k'] in ('S', 'G')], key=lambda e: (e['T'], e['k'] == 'G'))
    out = []
    last_by_side = {'h': None, 'a': None}
    for e in shots:
        side, opp = e['s'], 'a' if e['s'] == 'h' else 'h'
        T = e['T']
        if e['p'] >= 5 or e['p'] <= 0:   # straffläggning räknas inte (SHL lägger ibland avgörande straffmål i "period 0")
            continue
        own_pen, opp_pen = len(active(side, T)), len(active(opp, T))
        if opp_pen > own_pen:
            st = 'PP'
        elif own_pen > opp_pen:
            st = 'SH'
        elif e['p'] <= 3 and own_pen == 0:
            st = '5v5'
        else:
            st = 'EV'
        g_against = goalie(opp, T)
        g_own = goalie(side, T)
        en = g_against is None
        if e['k'] == 'G':
            # För mål gäller SHL:s egen markering (isEmptyNetGoal). Säger SHL att målvakten var kvar
            # men tidsstämplarna har honom ute (de kan skilja några sekunder när matchen tar slut),
            # räknas målet mot den målvakt som senast gick in.
            en = bool(e.get('en'))
            if not en and g_against is None:
                last = [(pid, pn) for t0, entering, pid, pn in gks[opp] if entering and t0 <= T]
                g_against = last[-1] if last else ('?', 'Okänd')
        if st == '5v5' and g_own is None:
            st = 'EV'   # eget mål tomt för extra utespelare
        x, y = e.get('x'), e.get('y')
        has_loc = isinstance(x, (int, float)) and isinstance(y, (int, float))
        is_goal = e['k'] == 'G'
        sec = e.get('sec')
        blocked = (not is_goal) and sec == -3
        on_goal = is_goal or (isinstance(sec, int) and sec >= 1)
        prev = last_by_side[side]
        rebound = prev is not None and prev['p'] == e['p'] and 0 <= T - prev['T'] <= CONFIG['rebound_sec']
        last_by_side[side] = e
        a = {'side': side, 'p': e['p'], 'T': T, 'goal': is_goal, 'blocked': blocked, 'on_goal': on_goal,
             'st': st, 'en': en, 'ps': e.get('ps', False), 'reb': rebound,
             'pid': e.get('pid'), 'pn': e.get('pn'), 'gk': g_against, 'as': e.get('as', []),
             'has_loc': has_loc, 'sec': sec}
        if has_loc:
            d = max(math.hypot(x, y) / 10.0, 0.3)
            ang = math.degrees(math.atan2(abs(y), x))   # 0 = rakt framifrån, >90 = bakom mållinjen
            a.update(x=x / 10.0, y=y / 10.0, dist=d, ang=ang)
        out.append(a)

        # Powerplaymål avslutar den tidigast utgående mindre utvisningen
        if is_goal and st == 'PP':
            act = [p for p in active(opp, T) if p['kind'] == 'mi']
            if act:
                min(act, key=lambda p: p['end'])['end'] = T

    # Antal powerplaylägen per lag: varje gång ett lag går från inget till numerärt överläge
    end_T = max([e['T'] for e in ev] + [3600])
    cuts = sorted({0, end_T} | {p['start'] for s_ in pens for p in pens[s_]} | {p['end'] for s_ in pens for p in pens[s_]})
    cuts = [c for c in cuts if 0 <= c <= end_T]
    pp_opps = {'h': 0, 'a': 0}
    pp_starts = []
    pp_time = {'h': 0, 'a': 0}        # sekunder i numerärt överläge
    prev_adv = {'h': False, 'a': False}
    for c0, c1 in zip(cuts, cuts[1:]):
        mid = (c0 + c1) / 2
        nh, na = len(active('h', mid)), len(active('a', mid))
        for side, adv in (('h', na > nh), ('a', nh > na)):
            pp_time[side] += (c1 - c0) if adv else 0
            if adv and not prev_adv[side]:
                pp_opps[side] += 1
                pp_starts.append([c0, side])
            prev_adv[side] = adv
    g['pp_opps'] = pp_opps
    g['pp_starts'] = pp_starts
    g['pp_time'] = pp_time
    return out


# ---------------------------------------------------------------- xG-modell

FEATURES = ['avstånd', 'log(avstånd)', 'vinkel', 'vinkel²', 'bakom mål', 'retur', 'powerplay', 'boxplay']
N_BASE = 1 + len(FEATURES)      # konstanten + de vanliga uppgifterna; därefter kommer rutnätet

# Rutnät avstånd (m) x vinkel (grader). Varje skott delas mellan de närmaste punkterna, så övergångarna
# blir mjuka. Behövs för att närmare mål inte alltid är farligare i SHL:s data: 2026/27 registreras många
# räddade skott 0-2 m från mål, och de går sällan in. Samma tal finns i hv71/xg/index.html (prob).
GRID_D = [1.5, 2.5, 3.5, 5, 7, 10, 14, 18]
GRID_A = [0, 25, 55, 90]
FEATURES += [f'rutnät {d} m, {v}°' for d in GRID_D for v in GRID_A]


def grid_weights(v, knots):
    """Vikt per punkt: ett värde mellan två punkter delas mellan dem, utanför hamnar allt på den yttersta."""
    w = [0.0] * len(knots)
    if v <= knots[0]:
        w[0] = 1.0
    elif v >= knots[-1]:
        w[-1] = 1.0
    else:
        i = next(i for i in range(len(knots) - 1) if knots[i] <= v < knots[i + 1])
        w[i + 1] = (v - knots[i]) / (knots[i + 1] - knots[i])
        w[i] = 1.0 - w[i + 1]
    return w


def feats(a):
    ang = a['ang'] / 90.0
    wd, wa = grid_weights(a['dist'], GRID_D), grid_weights(a['ang'], GRID_A)
    return [1.0, a['dist'], math.log(a['dist']), ang, ang * ang,
            1.0 if a['x'] < 0 else 0.0, 1.0 if a['reb'] else 0.0,
            1.0 if a['st'] == 'PP' else 0.0, 1.0 if a['st'] == 'SH' else 0.0] \
        + [d * v for d in wd for v in wa]


def model_shot(a):
    """Skott som xG-modellen gäller: oblockerade, med koordinat, inte straff och inte mot tom kasse."""
    return a['has_loc'] and not a['blocked'] and not a['ps'] and not a['en']


def solve(A, b):
    n = len(b)
    M = [row[:] + [b[i]] for i, row in enumerate(A)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[piv] = M[piv], M[c]
        if abs(M[c][c]) < 1e-12:
            raise ValueError('singulär matris')
        for r in range(n):
            if r != c:
                f = M[r][c] / M[c][c]
                if f:
                    for k in range(c, n + 1):
                        M[r][k] -= f * M[c][k]
    return [M[i][n] / M[i][i] for i in range(n)]


def invert(A):
    n = len(A)
    cols = []
    for i in range(n):
        e = [0.0] * n
        e[i] = 1.0
        cols.append(solve(A, e))
    return [[cols[j][i] for j in range(n)] for i in range(n)]


def sigmoid(z):
    if z >= 0:
        return 1 / (1 + math.exp(-z))
    ez = math.exp(z)
    return ez / (1 + ez)


def fold(gid):
    """Matchens grupp i korsvalideringen. Räknas ur match-id, så att den aldrig ändras när nya matcher tillkommer."""
    return int(hashlib.md5(gid.encode()).hexdigest(), 16) % CONFIG['folds']


def fit_logistic(X, y, ridge=1e-3, grid_ridge=1.0):
    """Logistisk regression. Rutnätet hålls tillbaka (grid_ridge) så att enstaka mål inte styr en punkt."""
    k = len(X[0])
    # standardisera kontinuerliga kolumner för stabil anpassning
    mean = [0.0] * k
    sd = [1.0] * k
    for j in range(1, min(k, N_BASE)):
        col = [r[j] for r in X]
        if len(set(col)) > 2:
            m = sum(col) / len(col)
            s = math.sqrt(sum((c - m) ** 2 for c in col) / len(col)) or 1.0
            mean[j], sd[j] = m, s
    Z = [[(r[j] - mean[j]) / sd[j] if j else 1.0 for j in range(k)] for r in X]
    nz = [[(j, v) for j, v in enumerate(z) if v] for z in Z]      # hoppa över nollorna, går mycket fortare
    b = [0.0] * k
    b[0] = math.log((sum(y) + 0.5) / (len(y) - sum(y) + 0.5))
    for _ in range(50):
        H = [[0.0] * k for _ in range(k)]
        g = [0.0] * k
        for z, yy in zip(nz, y):
            p = sigmoid(sum(b[j] * v for j, v in z))
            w = p * (1 - p)
            r = yy - p
            for n, (i, zi) in enumerate(z):
                g[i] += zi * r
                wz = w * zi
                Hi = H[i]
                for j, zj in z[n:]:
                    Hi[j] += wz * zj
        for i in range(k):
            for j in range(i):
                H[i][j] = H[j][i]
            if i:
                rg = ridge if i < N_BASE else grid_ridge
                H[i][i] += rg
                g[i] -= rg * b[i]
        step = solve(H, g)
        b = [bi + si for bi, si in zip(b, step)]
        if max(abs(s) for s in step) < 1e-9:
            break
    # tillbaka till ursprungsskala
    coef = [0.0] * k
    coef[0] = b[0] - sum(b[j] * mean[j] / sd[j] for j in range(1, k))
    for j in range(1, k):
        coef[j] = b[j] / sd[j]
    return coef


def predict(coef, a):
    return sigmoid(sum(c * f for c, f in zip(coef, feats(a))))


def auc(pred, y):
    pairs = sorted(zip(pred, y))
    rank_sum, n_pos, i = 0.0, 0, 0
    n = len(pairs)
    while i < n:
        j = i
        while j < n and pairs[j][0] == pairs[i][0]:
            j += 1
        avg = (i + j + 1) / 2
        for k in range(i, j):
            if pairs[k][1]:
                rank_sum += avg
                n_pos += 1
        i = j
    n_neg = n - n_pos
    if not n_pos or not n_neg:
        return None
    return (rank_sum - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)


def evaluate(pred, y, base_rate):
    n = len(y)
    if not n:
        return None
    eps = 1e-12
    ll = -sum(yy * math.log(max(p, eps)) + (1 - yy) * math.log(max(1 - p, eps)) for p, yy in zip(pred, y)) / n
    llb = -sum(yy * math.log(base_rate) + (1 - yy) * math.log(1 - base_rate) for yy in y) / n
    brier = sum((p - yy) ** 2 for p, yy in zip(pred, y)) / n
    order = sorted(range(n), key=lambda i: pred[i])
    calib = []
    for b in range(10):
        idx = order[b * n // 10:(b + 1) * n // 10]
        if idx:
            calib.append({'pred': round(sum(pred[i] for i in idx) / len(idx), 4),
                          'obs': round(sum(y[i] for i in idx) / len(idx), 4), 'n': len(idx)})
    return {'n': n, 'goals': int(sum(y)), 'xg': round(sum(pred), 1), 'logloss': round(ll, 4),
            'logloss_base': round(llb, 4), 'skill': round(1 - ll / llb, 3), 'auc': round(auc(pred, y) or 0, 3),
            'brier': round(brier, 4), 'calib': calib}


# ---------------------------------------------------------------- lagstyrka

def fit_ratings(teams, obs):
    """Poissonregression: log(mål) = mu + hemma + attack(lag) - försvar(motstånd), med N(0, sd²)-prior."""
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)
    k = 2 + 2 * n
    prec = [1e-6, 1 / 0.1 ** 2] + [1 / CONFIG['prior_sd'] ** 2] * (2 * n)
    b = [math.log(2.6), 0.0] + [0.0] * (2 * n)
    rows = []
    for o in obs:
        x = {0: 1.0, 2 + idx[o['att']]: 1.0, 2 + n + idx[o['def']]: -1.0}
        if o['home']:
            x[1] = 1.0
        rows.append((x, o['y']))
    H = None
    for _ in range(60):
        H = [[0.0] * k for _ in range(k)]
        g = [0.0] * k
        for x, y in rows:
            lam = math.exp(sum(b[j] * v for j, v in x.items()))
            for i, vi in x.items():
                g[i] += vi * (y - lam)
                for j, vj in x.items():
                    H[i][j] += lam * vi * vj
        for i in range(k):
            H[i][i] += prec[i]
            g[i] -= prec[i] * b[i]
        step = solve(H, g)
        b = [bi + si for bi, si in zip(b, step)]
        if max(abs(s) for s in step) < 1e-9:
            break
    cov = invert(H)
    return b, cov, idx


def cholesky(A):
    n = len(A)
    L = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1):
            s = A[i][j] - sum(L[i][m] * L[j][m] for m in range(j))
            if i == j:
                L[i][j] = math.sqrt(max(s, 1e-12))
            else:
                L[i][j] = s / L[j][j]
    return L


def poisson(rng, lam):
    L = math.exp(-lam)
    k, p = 0, 1.0
    while True:
        p *= rng.random()
        if p <= L:
            return k
        k += 1


def simulate(teams, table, remaining, b, cov, idx, rng):
    n = len(teams)
    L = cholesky(cov)
    k = len(b)
    pos_count = {t: [0] * n for t in teams}
    pts_samples = {t: [] for t in teams}
    rem = [(idx[g['home']['uuid']], idx[g['away']['uuid']]) for g in remaining]
    base_pts = [table[t]['pts'] for t in teams]
    base_gd = [table[t]['gf'] - table[t]['ga'] for t in teams]
    base_gf = [table[t]['gf'] for t in teams]
    for _ in range(CONFIG['sims']):
        z = [rng.gauss(0, 1) for _ in range(k)]
        th = [b[i] + sum(L[i][j] * z[j] for j in range(i + 1)) for i in range(k)]
        mu, hadv = th[0], th[1]
        att, de = th[2:2 + n], th[2 + n:]
        pts, gd, gf = base_pts[:], base_gd[:], base_gf[:]
        for h, a in rem:
            lh = math.exp(mu + hadv + att[h] - de[a])
            la = math.exp(mu + att[a] - de[h])
            gh, ga = poisson(rng, lh), poisson(rng, la)
            if gh == ga:
                if rng.random() < lh / (lh + la):
                    gh += 1
                    pts[h] += 2
                    pts[a] += 1
                else:
                    ga += 1
                    pts[a] += 2
                    pts[h] += 1
            elif gh > ga:
                pts[h] += 3
            else:
                pts[a] += 3
            gd[h] += gh - ga
            gd[a] += ga - gh
            gf[h] += gh
            gf[a] += ga
        order = sorted(range(n), key=lambda i: (-pts[i], -gd[i], -gf[i], rng.random()))
        for pos, i in enumerate(order):
            pos_count[teams[i]][pos] += 1
        for i in range(n):
            pts_samples[teams[i]].append(pts[i])
    return pos_count, pts_samples


# ---------------------------------------------------------------- skottzoner
# Zoner i meter: x = ut från mållinjen, y = i sidled. Ritas likadant på skottsidan (rects).
ZONES = [
    {'name': 'Framför mål', 'rects': [[0, 5, -4, 4]]},
    {'name': 'Slottet', 'rects': [[0, 11, -7, 7]]},              # minus Framför mål
    {'name': 'Högt i slottet', 'rects': [[11, 16, -7, 7]]},
    {'name': 'Kanterna', 'rects': [[0, 16, -15, -7], [0, 16, 7, 15]]},
    {'name': 'Blålinjen och längre', 'rects': [[16, 24, -15, 15]]},
    {'name': 'Bakom mål', 'rects': [[-4, 0, -15, 15]]},
]


def shl_special(teams_ref, T):
    """SHL:s egna säsongssiffror för powerplay och boxplay (samma som shl.se/statistik):
    antal lägen, mål och speltid per lag. None om något saknas eller inte gäller samma matcher som våra."""
    try:
        ssgt = (get('/sports-v2/season-series-game-types-filter') or {}).get('ssgtUuid')
        rows = {}
        for lab, cat, ks in (('for', 'teams_powerplay', ('PPOpp', 'PPG', 'PPTime')),
                             ('ag', 'teams_penaltyKilling', ('PKOpp', 'PPGA', 'PKTime'))):
            d = get('/statistics-v2/stats-info/' + cat, {'ssgtUuid': ssgt, 'count': 100})
            for x in (d or [{}])[0].get('stats') or []:
                info = x.get('info') or {}
                sec = 0
                for q in str(x[ks[2]]).split(':'):
                    sec = sec * 60 + int(q)
                rows.setdefault(info.get('teamCode') or info.get('code'), {'gp': int(x['GP'])})[lab] = \
                    {'opp': int(x[ks[0]]), 'g': int(x[ks[1]]), 't': sec}
        out = {}
        for u, v in T.items():
            q = rows.get(teams_ref[u]['code'])
            if not q or 'for' not in q or 'ag' not in q or q['gp'] != int(v['gp']) or not q['for']['opp'] or not q['ag']['opp']:
                raise ValueError(f"{teams_ref[u]['code']}: saknas eller gäller andra matcher")
            out[u] = q
        return out
    except Exception as e:  # noqa: BLE001
        log('SHL:s powerplaystatistik kunde inte användas, räknar ur utvisningarna i stället:', type(e).__name__, e)
        return None


def shl_match_pp(g, side, season_code):
    """SHL:s egna antal powerplay och boxplay i en match: [[period, pp, bp], ...], period 0 = hela matchen.
    Sparas i cachen; nyss spelade matcher hämtas om. None om det saknas."""
    path = os.path.join(ROOT, CONFIG['cache_dir'], season_code, 'pp_match.json')
    try:
        with open(path, encoding='utf-8') as f:
            saved = json.load(f)
    except Exception:  # noqa: BLE001
        saved = {}
    age = 1e9
    try:
        age = (dt.datetime.now(dt.timezone.utc) - dt.datetime.fromisoformat(g['start'].replace('Z', '+00:00'))).total_seconds()
    except Exception:  # noqa: BLE001
        pass
    if g['uuid'] in saved and age > CONFIG['refetch_hours'] * 3600:
        return saved[g['uuid']]
    try:
        d = get('/gameday/team-stats/' + g['uuid'], tries=2)
        rows = []
        for st in d['home' if side == 'h' else 'away']['statistics']:
            v = {k['key']: k['value'] for k in st['parsedTotalStatistics']}
            if int(st['period']) <= 4 and 'NumPP' in v and 'NumSH' in v:
                rows.append([int(st['period']), int(v['NumPP']), int(v['NumSH'])])
        rows.sort()
        if not rows or rows[0][0] != 0:
            raise ValueError('hela matchen saknas')
    except Exception as e:  # noqa: BLE001
        log('  SHL:s powerplay saknas för', g['uuid'], type(e).__name__, e)
        return saved.get(g['uuid'])
    saved[g['uuid']] = rows
    save_json(path, saved, compact=True)
    return rows


def pp_attempts(games, att_by_game, shl=None):
    """Powerplay ('for') och boxplay ('ag') för alla lag, till delen Powerplay och boxplay på skottsidan.
    Räknas om vid varje körning. Per lag: opp = antal powerplaylägen, t = sekunder, g = alla mål utom straffar
    (även i tom kasse), resten utan tom kasse: n = skottförsök, on = på mål, gn = mål, blk = blockerade,
    xg = förväntade mål, near = oblockerade skott närmare än 6 m."""
    keys = ('gp', 'opp', 't', 'g', 'n', 'on', 'gn', 'blk', 'xg', 'near')
    out = {}
    for g in games:
        al = att_by_game.get(g['uuid'])
        if al is None:
            continue
        ref = {'h': g['home'], 'a': g['away']}
        for side, o in (('h', 'a'), ('a', 'h')):
            m = dict.fromkeys(keys, 0)
            m.update(gp=1, opp=g['pp_opps'][side], t=g['pp_time'][side])
            for a in al:
                if a['side'] != side or a['st'] != 'PP' or a['ps'] or a['p'] > 4:
                    continue
                m['g'] += a['goal']
                if a['en'] or not a['has_loc']:
                    continue
                m['n'] += 1
                m['on'] += a['on_goal']
                m['gn'] += a['goal']
                m['blk'] += a['blocked']
                if not a['blocked']:
                    m['xg'] += a.get('xg', 0.0)
                    m['near'] += a['dist'] < 6
            for tm, lab in ((ref[side], 'for'), (ref[o], 'ag')):
                t = out.setdefault(tm['uuid'], {'name': tm['name'], 'code': tm['code'],
                                                'for': dict.fromkeys(keys, 0), 'ag': dict.fromkeys(keys, 0)})
                for k in keys:
                    t[lab][k] += m[k]
    for u, t in out.items():
        for lab in ('for', 'ag'):
            t[lab]['xg'] = round(t[lab]['xg'], 3)
            t[lab]['en'] = t[lab]['g'] - t[lab]['gn']      # mål i tom kasse
            if shl:                                        # SHL:s egna lägen, mål och speltid
                t[lab].update(shl[u][lab])
    return list(out.values())


def zone_of(x, y):
    ay = abs(y)
    if x < 0:
        return 5
    if x <= 5 and ay <= 4:
        return 0
    if x <= 11 and ay <= 7:
        return 1
    if x <= 16 and ay <= 7:
        return 2
    if x <= 16:
        return 3
    return 4


# ---------------------------------------------------------------- hjälp

def goal_pmf(xgs):
    """Exakt fördelning för antal mål när varje skott går in med sin xG (Poisson-binomial)."""
    pmf = [1.0]
    for p in xgs:
        nxt = [0.0] * (len(pmf) + 1)
        for k, v in enumerate(pmf):
            nxt[k] += v * (1 - p)
            nxt[k + 1] += v * p
        pmf = nxt
    return pmf


def outcome(mine, theirs):
    """(vinst, oavgjort) efter 60 minuter om matchen spelas om med samma chanser. Exakt, ingen slump."""
    a, b = goal_pmf(mine), goal_pmf(theirs)
    cum = [0.0]
    for v in b:
        cum.append(cum[-1] + v)
    win = sum(pa * cum[min(i, len(b))] for i, pa in enumerate(a))
    tie = sum(pa * (b[i] if i < len(b) else 0.0) for i, pa in enumerate(a))
    return win, tie


def points_interval(games, lo=0.05, hi=0.95):
    """Exakt poängfördelning givet varje matchs (vinst, oavgjort). Oavgjort ger 2 eller 1 poäng, hälften var."""
    dist = [1.0]
    for w, t in games:
        l_ = max(0.0, 1 - w - t)
        nxt = [0.0] * (len(dist) + 3)
        for k, v in enumerate(dist):
            nxt[k] += v * l_
            nxt[k + 1] += v * t / 2
            nxt[k + 2] += v * t / 2
            nxt[k + 3] += v * w
        dist = nxt
    c, a, b = 0.0, None, None
    for k, v in enumerate(dist):
        c += v
        if a is None and c >= lo:
            a = k
        if b is None and c >= hi:
            b = k
    return a, b

def pct(a, b):
    return round(100.0 * a / b, 1) if b else None


def quantile(v, q):
    v = sorted(v)
    if not v:
        return None
    i = q * (len(v) - 1)
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    return v[lo] + (v[hi] - v[lo]) * (i - lo)


def wilson(k, n, z=1.645):
    if not n:
        return None, None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return round(100 * (c - h), 1), round(100 * (c + h), 1)


# SHL:s förkortningar för utvisningar. Bara de vi är säkra på översätts; okända visas som SHL skriver dem.
EV_ST = {'5v5': 0, 'PP': 1, 'SH': 2, 'EV': 3}


def event_row(gi, a, side, nidx):
    """En rad per skottförsök (se kommentaren vid 'events' i main). Fält 12: motståndarens skytt
    vid deras skott, motståndarens målvakt vid HV71:s skott."""
    mine_ = a['side'] == side
    fl = (1 if a['goal'] else 0) | (2 if a['on_goal'] else 0) | (4 if a['blocked'] else 0) \
        | (8 if a['en'] else 0) | (16 if a['ps'] else 0) | (32 if a['reb'] else 0)
    gk = nidx(a['gk'][0], a['gk'][1]) if a['gk'] else -1
    if mine_:
        who, other = nidx(a['pid'], a['pn']), gk
        ass = [nidx(pid, pn) for pid, pn in a['as'][:2]] if a['goal'] else []
    else:
        who, other = gk, nidx(a['pid'], a['pn'])
        ass = []
    ass += [-1] * (2 - len(ass))
    return [gi, a['T'], 1 if mine_ else 0, round(a['xg'], 4), fl, EV_ST[a['st']],
            r(a.get('x'), 1), r(a.get('y'), 1), who, ass[0], ass[1],
            zone_of(a['x'], a['y']) if a['has_loc'] else -1, other]


def pen_rows(gi, ev, side, nidx):
    """[match, tid (s), HV71=1/motst=0, längd som SHL skriver den, spelare, förseelse]"""
    out = []
    for e in ev:
        if e['k'] != 'P' or not 1 <= e['p'] <= 4:
            continue
        mins = e['mi'] or e['be'] or (4 if e['dm'] else 0) or (5 if e['ma'] or e['mp'] else 0)
        code = e.get('off') or ''
        out.append([gi, e['T'], 1 if e['s'] == side else 0, e.get('desc') or (f'{mins} min' if mins else ''),
                    nidx(e.get('pid'), e.get('pn')) if e.get('pn') else -1, OFFENCE.get(code.upper(), code)])
    return sorted(out, key=lambda x: x[1])


def r(x, n=2):
    return None if x is None else round(x, n)


def rank_of(values, key, higher_better=True):
    vals = [(v[key], t) for t, v in values.items() if v.get(key) is not None]
    vals.sort(key=lambda x: -x[0] if higher_better else x[0])
    return {t: i + 1 for i, (_, t) in enumerate(vals)}


# ---------------------------------------------------------------- huvudprogram

def main():
    rng = random.Random(CONFIG['seed'])
    if len(sys.argv) > 1 and sys.argv[1] == '--sims':
        CONFIG['sims'] = int(sys.argv[2])
    series, regular, seasons = seasons_info()
    cur = seasons[0]
    log('Säsong:', cur['label'], '| tränar xG på:', ', '.join(s['label'] for s in seasons[1:]))

    # --- Träningsdata (tidigare säsonger)
    train_X, train_y, ps_goals, ps_n = [], [], 0, 0
    train_games = 0
    for s in seasons[1:]:
        games = load_games(s, schedule(s['uuid'], series, regular), with_teamstats=False)
        for g in games:
            if not g.get('data'):
                continue
            att = attempts_safe(g)
            if att is None:
                continue
            train_games += 1
            for a in att:
                if a['ps']:
                    ps_n += 1
                    ps_goals += a['goal']
                if model_shot(a):
                    train_X.append(feats(a))
                    train_y.append(1 if a['goal'] else 0)
    log(f'Träning: {len(train_y)} skott, {sum(train_y)} mål från {train_games} matcher')
    coef = fit_logistic(train_X, train_y)
    base_rate = sum(train_y) / len(train_y)
    ps_xg = (ps_goals + 3) / (ps_n + 10)   # straffar: observerad andel, lätt krympt mot 30 %
    train_eval = evaluate([sigmoid(sum(c * f for c, f in zip(coef, x))) for x in train_X], train_y, base_rate)

    prior_coef = coef

    # --- Den här säsongen
    games = load_games(cur, schedule(cur['uuid'], series, regular), with_teamstats=True)
    teams_ref = {}
    for g in games:
        for s in ('home', 'away'):
            teams_ref[g[s]['uuid']] = g[s]
    hv = next((u for u, t in teams_ref.items()
               if CONFIG['team_code'] in (t['code'], t['name'], t['long'])), None)
    if not hv:
        raise SystemExit('Hittar inte ' + CONFIG['team_code'] + ' i spelschemat')
    teams = sorted(teams_ref)

    def blank():
        return {k: 0.0 for k in (
            'gp', 'w', 'otw', 'otl', 'l', 'pts', 'gf', 'ga',
            'cf', 'ca', 'ff', 'fa', 'sf', 'sa', 'xgf', 'xga',
            'cf5', 'ca5', 'ff5', 'fa5', 'sf5', 'sa5', 'gf5', 'ga5', 'xgf5', 'xga5',
            'ppg', 'ppo', 'ppga', 'ppoa', 'ts_games')}
    T = {t: blank() for t in teams}
    eval_pred, eval_y = [], []
    hv_games, players, goalies = [], {}, {}
    hv_ctx_games = []                        # HV71:s matcher med skott, för spelarsidan
    shotmap = {'for': [], 'against': []}
    # Händelser i HV71:s matcher, en rad per skottförsök, så att sidan kan filtrera själv.
    # [match, tid (s), HV71=1/motst=0, xG, flaggor, spelläge, x, y, spelare/målvakt, assist1, assist2, zon, motståndare]
    # flaggor: 1 mål, 2 på mål, 4 blockerat, 8 tom kasse, 16 straff. Spelläge: 0 5v5, 1 PP, 2 SH, 3 annat lika
    events, names, name_idx, pens = [], [], {}, []
    ST = {'5v5': 0, 'PP': 1, 'SH': 2, 'EV': 3}

    def nidx(pid, name):
        if not pid or pid == '?':
            return -1
        if pid not in name_idx:
            name_idx[pid] = len(names)
            names.append(name)
        return name_idx[pid]
    played = [g for g in games if g['state'] == 'post-game']
    played.sort(key=lambda g: g['start'])
    rating_obs = []

    # --- xG för årets skott. SHL:s koordinater kan skilja mellan säsonger, så modellen
    # tränas på årets matcher med korsvalidering: varje match får sin xG från en modell
    # som tränats på de andra matcherna (grupperat per match, inget läckage).
    att_by_game = {}
    for g in played:
        if g.get('data'):
            a_ = attempts_safe(g)
            if a_ is not None:
                att_by_game[g['uuid']] = a_
    cur_rows = [(gid, a) for gid, al in att_by_game.items() for a in al if model_shot(a)]
    xg_mode = 'cv'
    if len(cur_rows) >= CONFIG['min_shots_current']:
        fold_of = {gid: fold(gid) for gid in att_by_game}
        for k in range(CONFIG['folds']):
            tr_rows = [(feats(a), int(a['goal'])) for gid, a in cur_rows if fold_of[gid] != k]
            ck = fit_logistic([x for x, _ in tr_rows], [y for _, y in tr_rows])
            for gid, a in cur_rows:
                if fold_of[gid] == k:
                    a['xg_m'] = predict(ck, a)
        coef = fit_logistic([feats(a) for _, a in cur_rows], [int(a['goal']) for _, a in cur_rows])
    else:
        xg_mode = 'prior'
        for _, a in cur_rows:
            a['xg_m'] = predict(prior_coef, a)
    # jämförelse: hur hade förra säsongernas modell klarat i år?
    prior_on_current = evaluate([predict(prior_coef, a) for _, a in cur_rows], [int(a['goal']) for _, a in cur_rows], base_rate) if cur_rows else None
    log(f'xG-läge: {xg_mode}, {len(cur_rows)} skott i år')
    pp_check = [0, 0]
    xp_games = {t: [] for t in teams}        # (vinst, oavgjort) per match ur chanserna, för förväntade poäng
    team_games = {t: [] for t in teams}      # matchlogg per lag (för form och inför-matcher)
    players_all = {t: {} for t in teams}     # skyttar per lag
    goalies_all = {t: {} for t in teams}     # målvakter per lag
    # Var i kassen: SHL:s målsektion sett från skytten (7 8 9 uppe, 4 5 6 mitten, 1 2 3 nere).
    # 10, 51, 52 = målvakten ur position eller tom kasse – räknas som "x" och visas inte i rutnätet.
    net = {'league': [0] * 9, 'gk': {}, 'sh': {}, 'team': {t: {'for': [0] * 9, 'ag': [0] * 9, 'xf': 0, 'xa': 0} for t in teams}}
    starters = {}                            # senaste startmålvakt per lag

    for g in played:
        H, A = g['home']['uuid'], g['away']['uuid']
        # tabell från resultaten
        hw = g['hwin']
        extra = g['ot'] or g['so']
        for me, opp, win, gf, ga in ((H, A, hw, g['hs'], g['as']), (A, H, not hw, g['as'], g['hs'])):
            t = T[me]
            t['gp'] += 1
            t['gf'] += gf or 0
            t['ga'] += ga or 0
            if win:
                t['otw' if extra else 'w'] += 1
                t['pts'] += 2 if extra else 3
            else:
                t['otl' if extra else 'l'] += 1
                t['pts'] += 1 if extra else 0
        if not g.get('data'):
            continue
        att = att_by_game.get(g['uuid'])
        if att is None:
            continue
        per_side = {s: {k: 0.0 for k in ('c', 'f', 's', 'g', 'xg', 'c5', 'f5', 's5', 'g5', 'xg5', 'reg_g', 'reg_xg', 'ppg',
                                         'q', 'qx', 'qg')}
                    for s in 'ha'}
        xg_list = {'h': [], 'a': []}
        for a in att:
            if a['ps']:
                xg = ps_xg
            elif model_shot(a):
                xg = a['xg_m']
                eval_pred.append(xg)
                eval_y.append(1 if a['goal'] else 0)
            else:
                xg = 0.0
            a['xg'] = xg
            s = per_side[a['side']]
            s['c'] += 1
            s['f'] += not a['blocked']
            s['s'] += a['on_goal']
            s['g'] += a['goal']
            s['xg'] += xg
            s['ppg'] += a['goal'] and a['st'] == 'PP'
            if model_shot(a):      # skottkvalitet: oblockerade skott, inte straff och inte mot tom kasse
                s['q'] += 1
                s['qx'] += xg
                s['qg'] += a['goal']
            if a['p'] <= 3:
                s['reg_g'] += a['goal'] and not a['en']
                s['reg_xg'] += xg
                if not a['en']:
                    xg_list[a['side']].append(xg)
            if a['st'] == '5v5' and not a['en']:
                s['c5'] += 1
                s['f5'] += not a['blocked']
                s['s5'] += a['on_goal']
                s['g5'] += a['goal']
                s['xg5'] += xg
        pw_h, pt_ = outcome(xg_list['h'], xg_list['a'])
        pw_a = max(0.0, 1 - pw_h - pt_)
        xp_games[H].append((pw_h, pt_))
        xp_games[A].append((pw_a, pt_))
        g['fair'] = {'h': (pw_h, pt_), 'a': (pw_a, pt_)}
        ts_h = (g['data'].get('ts') or {}).get('h') or {}
        if ts_h.get('G') == g['hs'] and ts_h.get('SOG') is not None:
            pp_check[0] += 1
            pp_check[1] += (int(per_side['h']['s']) == ts_h['SOG'])
        for side, me in (('h', H), ('a', A)):
            o = 'a' if side == 'h' else 'h'
            t = T[me]
            m, th = per_side[side], per_side[o]
            for k1, k2, src in (('cf', 'ca', 'c'), ('ff', 'fa', 'f'), ('sf', 'sa', 's'), ('xgf', 'xga', 'xg'),
                                ('cf5', 'ca5', 'c5'), ('ff5', 'fa5', 'f5'), ('sf5', 'sa5', 's5'),
                                ('gf5', 'ga5', 'g5'), ('xgf5', 'xga5', 'xg5')):
                t[k1] += m[src]
                t[k2] += th[src]
            # powerplay ur matchhändelserna – byts mot SHL:s egna säsongssiffror längre ner (shl_special)
            t['ppg'] += m['ppg']
            t['ppo'] += g['pp_opps'][side]
            t['ppga'] += th['ppg']
            t['ppoa'] += g['pp_opps'][o]
            w = CONFIG['goal_weight']
            rating_obs.append({'att': me, 'def': H if me == A else A, 'home': side == 'h',
                               'y': w * m['reg_g'] + (1 - w) * m['reg_xg']})

        # --- samma grunddata för alla lag (används av inför-inläggen)
        for side, me in (('h', H), ('a', A)):
            o = 'a' if side == 'h' else 'h'
            won = g['hwin'] if side == 'h' else not g['hwin']
            team_games[me].append({
                'date': g['start'][:10], 'home': side == 'h', 'opp': A if side == 'h' else H,
                'gf': (g['hs'] if side == 'h' else g['as']), 'ga': (g['as'] if side == 'h' else g['hs']),
                'won': won, 'ot': g['ot'] and not g['so'], 'so': g['so'],
                'xgf': per_side[side]['xg'], 'xga': per_side[o]['xg'],
                'xgf5': per_side[side]['xg5'], 'xga5': per_side[o]['xg5'],
                'cf5': per_side[side]['c5'], 'ca5': per_side[o]['c5'], 'g': g['uuid'],
                'qf': [per_side[side][k] for k in ('q', 'qx', 'qg')], 'qa': [per_side[o][k] for k in ('q', 'qx', 'qg')]})
            first_in = sorted([e for e in g['data']['ev'] if e['k'] == 'K' and e['in'] and e['s'] == side],
                              key=lambda e: e['T'])
            if first_in:
                starters[me] = {'name': first_in[0]['pn'], 'pid': first_in[0].get('pid'), 'date': g['start'][:10]}
        for a in att:
            team = H if a['side'] == 'h' else A
            dteam = A if a['side'] == 'h' else H
            if a['goal'] and not a['en'] and not a['ps']:
                sec = a.get('sec')
                ok = isinstance(sec, int) and 1 <= sec <= 9
                gk = a['gk'] if a['gk'] and a['gk'][0] != '?' else None
                if ok:
                    net['league'][sec - 1] += 1
                    net['team'][team]['for'][sec - 1] += 1
                    net['team'][dteam]['ag'][sec - 1] += 1
                else:
                    net['team'][team]['xf'] += 1
                    net['team'][dteam]['xa'] += 1
                for key, pid, nm in (('sh', a['pid'], a['pn']), ('gk', gk and gk[0], gk and gk[1])):
                    if pid:
                        rec = net[key].setdefault(pid, {'name': nm, 'n': [0] * 9, 'x': 0})
                        if ok:
                            rec['n'][sec - 1] += 1
                        else:
                            rec['x'] += 1
            if a['pid']:
                pl = players_all[team].setdefault(a['pid'], {'name': a['pn'], 'g': 0, 'a': 0, 'ixg': 0.0, 'sog': 0, 'games': set()})
                pl['ixg'] += a['xg']
                pl['sog'] += a['on_goal']
                pl['g'] += a['goal']
                pl['games'].add(g['uuid'])
            if a['goal']:
                for pid, pn in a['as'][:2]:
                    if pid:
                        pl = players_all[team].setdefault(pid, {'name': pn, 'g': 0, 'a': 0, 'ixg': 0.0, 'sog': 0, 'games': set()})
                        pl['a'] += 1
                        pl['games'].add(g['uuid'])
            gk = a['gk']
            if gk and gk[0] != '?' and not a['en'] and not a['blocked'] and not a['ps']:
                gl = goalies_all[dteam].setdefault(gk[0], {'name': gk[1], 'sa': 0, 'ga': 0, 'xga': 0.0, 'games': set()})
                gl['sa'] += a['on_goal']
                gl['ga'] += a['goal']
                gl['xga'] += a['xg']
                gl['games'].add(g['uuid'])
                k = '5v5' if a['st'] == '5v5' else 'bp' if a['st'] == 'PP' else None   # skyttens PP = målvaktens boxplay
                if k:
                    sk = gl.setdefault('st', {}).setdefault(k, [0, 0.0])
                    sk[0] += a['goal']
                    sk[1] += a['xg']

        if hv in (H, A):
            side = 'h' if hv == H else 'a'
            o = 'a' if side == 'h' else 'h'
            opp = teams_ref[A if side == 'h' else H]
            # rättvis vinstchans: exakt sannolikhet om matchen spelas om med samma chanser
            fw, ft = g['fair'][side]
            my_score = g['hs'] if side == 'h' else g['as']
            their_score = g['as'] if side == 'h' else g['hs']
            won = (g['hwin'] if side == 'h' else not g['hwin'])
            ts = g['data'].get('ts') or {}
            hv_games.append({
                'date': g['start'][:10], 'uuid': g['uuid'], 'home': side == 'h', 'opp': opp['name'], 'opp_code': opp['code'],
                'gf': my_score, 'ga': their_score, 'res': ('V' if won else 'F') + ('ÖT' if g['ot'] and not g['so'] else 'SL' if g['so'] else ''),
                'pts': (2 if (g['ot'] or g['so']) else 3) if won else (1 if (g['ot'] or g['so']) else 0),
                'sf': int(per_side[side]['s']), 'sa': int(per_side[o]['s']),

                'cf': int(per_side[side]['c']), 'ca': int(per_side[o]['c']),
                'xgf': r(per_side[side]['xg']), 'xga': r(per_side[o]['xg']),
                'xgf5': r(per_side[side]['xg5']), 'xga5': r(per_side[o]['xg5']),
                'cf5': int(per_side[side]['c5']), 'ca5': int(per_side[o]['c5']),
                'gf5': int(per_side[side]['g5']), 'ga5': int(per_side[o]['g5']),
                'p_win': round(fw + ft / 2, 3), 'p_reg_win': round(fw, 3),
                'p_tie': round(ft, 3), 'xpts': round(3 * fw + 1.5 * ft, 3),
                'ppo': g['pp_opps'][side], 'ppoa': g['pp_opps'][o],
                'ppt': g['pp_time'][side], 'ppta': g['pp_time'][o],
                'pps': [[T, 1 if sd == side else 0] for T, sd in g.get('pp_starts', [])],
            })
            gi = len(hv_games) - 1
            shl_m = shl_match_pp(g, side, cur['code'])      # SHL:s egna antal, annars vårt ur utvisningarna
            if shl_m:
                hv_games[gi].update(ppo=shl_m[0][1], ppoa=shl_m[0][2], ppshl=shl_m[1:])
            hv_ctx_games.append({'g': g, 'att': att, 'side': side})
            for a in att:
                events.append(event_row(gi, a, side, nidx))
            pens.extend(pen_rows(gi, g['data']['ev'], side, nidx))
            # spelare, målvakter, skottkarta
            for a in att:
                if a['side'] == side:
                    if a['pid']:
                        pl = players.setdefault(a['pid'], {'name': a['pn'], 'g': 0, 'a1': 0, 'a2': 0, 'c': 0, 'f': 0, 's': 0,
                                                           'ixg': 0.0, 'g_ne': 0, 'pp_g': 0, 'games': set()})
                        pl['c'] += 1
                        pl['f'] += not a['blocked']
                        pl['s'] += a['on_goal']
                        pl['ixg'] += a['xg']
                        pl['games'].add(g['uuid'])
                        if a['goal']:
                            pl['g'] += 1
                            pl['g_ne'] += not a['en']
                            pl['pp_g'] += a['st'] == 'PP'
                    if a['goal']:
                        for i, (pid, pn) in enumerate(a['as'][:2]):
                            if pid:
                                pl = players.setdefault(pid, {'name': pn, 'g': 0, 'a1': 0, 'a2': 0, 'c': 0, 'f': 0, 's': 0,
                                                              'ixg': 0.0, 'g_ne': 0, 'pp_g': 0, 'games': set()})
                                pl['a1' if i == 0 else 'a2'] += 1
                                pl['games'].add(g['uuid'])
                    if model_shot(a):
                        shotmap['for'].append([r(a['x'], 1), r(a['y'], 1), r(a['xg'], 3), int(a['goal']), a['st'], g['start'][:10]])
                else:
                    gk = a['gk']
                    if gk and gk[0] != '?' and not a['en'] and not a['blocked'] and not a['ps']:
                        gl = goalies.setdefault(gk[0], {'name': gk[1], 'sa': 0, 'ga': 0, 'xga': 0.0, 'fa': 0, 'games': set(),
                                                        'sa5': 0, 'ga5': 0, 'xga5': 0.0})
                        gl['fa'] += 1
                        gl['sa'] += a['on_goal']
                        gl['ga'] += a['goal']
                        gl['xga'] += a['xg']
                        gl['games'].add(g['uuid'])
                        if a['st'] == '5v5':
                            gl['sa5'] += a['on_goal']
                            gl['ga5'] += a['goal']
                            gl['xga5'] += a['xg']
                    if model_shot(a):
                        shotmap['against'].append([r(a['x'], 1), r(a['y'], 1), r(a['xg'], 3), int(a['goal']), a['st'], g['start'][:10]])

    # --- Ligasnitt per skottzon och spelläge (oblockerade skott, utan tom kasse och straffar)
    STC = {'5v5': 0, 'PP': 1, 'SH': 2, 'EV': 3}
    zl = [[[0, 0, 0.0] for _ in range(4)] for _ in ZONES]
    for al in att_by_game.values():
        for a in al:
            if not a['has_loc'] or a['blocked'] or a['en'] or a['ps'] or a['p'] > 4:
                continue
            c = zl[zone_of(a['x'], a['y'])][STC[a['st']]]
            c[0] += 1
            c[1] += a['goal']
            c[2] += a.get('xg', 0.0)
    # Powerplay och boxplay för säsongen: SHL:s egna tal, så att det är samma som på shl.se (Henrik 25 dec 2026)
    shl_pp = shl_special(teams_ref, T)
    if shl_pp:
        for u, q in shl_pp.items():
            T[u].update(ppg=q['for']['g'], ppo=q['for']['opp'], ppga=q['ag']['g'], ppoa=q['ag']['opp'])
    pp_sum = {k: sum(T[t][k] for t in teams) for k in ('ppg', 'ppo', 'ppga', 'ppoa')}
    special = {'shl': bool(shl_pp), 'ppp': pct(pp_sum['ppg'], pp_sum['ppo']),
               'pkp': r(100 - 100 * pp_sum['ppga'] / pp_sum['ppoa'], 1) if pp_sum['ppoa'] else None}
    shotzones = {'zones': ZONES, 'team_games': 2 * len(att_by_game),
                 'league': [[[c[0], c[1], round(c[2], 2)] for c in z] for z in zl],
                 'pp': pp_attempts(games, att_by_game, shl_pp)}

    # --- Modellutvärdering på den här säsongen (osedd data)
    model_eval = evaluate(eval_pred, eval_y, base_rate)

    # --- Lagstyrka + simulering
    b, cov, idx = fit_ratings(teams, rating_obs)
    n = len(teams)
    remaining = [g for g in games if g['state'] != 'post-game']
    pos_count, pts_samples = simulate(teams, T, remaining, b, cov, idx, rng)

    # --- Härledda lagmått
    league = {}
    for t in teams:
        v = T[t]
        sh5 = v['gf5'] / v['sf5'] if v['sf5'] else None
        sv5 = 1 - v['ga5'] / v['sa5'] if v['sa5'] else None
        league[t] = {
            'cfp5': pct(v['cf5'], v['cf5'] + v['ca5']), 'ffp5': pct(v['ff5'], v['ff5'] + v['fa5']),
            'xgfp5': pct(v['xgf5'], v['xgf5'] + v['xga5']), 'xgfp': pct(v['xgf'], v['xgf'] + v['xga']),
            'gfp': pct(v['gf'], v['gf'] + v['ga']),
            'sh5': r(100 * sh5, 1) if sh5 is not None else None, 'sv5': r(100 * sv5, 1) if sv5 is not None else None,
            'pdo5': r(100 * (sh5 + sv5), 1) if sh5 is not None and sv5 is not None else None,
            'ppp': pct(v['ppg'], v['ppo']), 'pkp': r(100 - 100 * v['ppga'] / v['ppoa'], 1) if v['ppoa'] else None,
            'xgfpg': r(v['xgf'] / v['gp'], 2) if v['gp'] else None, 'xgapg': r(v['xga'] / v['gp'], 2) if v['gp'] else None,
            'gax': r(v['gf'] - v['xgf'], 1),
        }
    ranks = {}
    for key, hb in (('pts', True), ('cfp5', True), ('ffp5', True), ('xgfp5', True), ('xgfp', True), ('gfp', True),
                    ('sh5', True), ('sv5', True), ('pdo5', True), ('ppp', True), ('pkp', True),
                    ('xgfpg', True), ('xgapg', False)):
        src = {t: ({'pts': T[t]['pts']} if key == 'pts' else league[t]) for t in teams}
        ranks[key] = rank_of(src, key, hb)

    cur_order = sorted(teams, key=lambda t: (-T[t]['pts'], -(T[t]['gf'] - T[t]['ga']), -T[t]['gf']))
    zones = CONFIG['zones']
    table = []
    for pos, t in enumerate(cur_order, 1):
        v = T[t]
        pc = pos_count[t]
        sims = CONFIG['sims']
        ps = pts_samples[t]
        i = idx[t]
        table.append({
            'pos': pos, 'uuid': t, 'name': teams_ref[t]['name'], 'code': teams_ref[t]['code'], 'hv': t == hv,
            'gp': int(v['gp']), 'w': int(v['w']), 'otw': int(v['otw']), 'otl': int(v['otl']), 'l': int(v['l']),
            'pts': int(v['pts']), 'gf': int(v['gf']), 'ga': int(v['ga']),
            'xgf': r(v['xgf'], 1), 'xga': r(v['xga'], 1), **league[t],
            'att': r(b[2 + i], 3), 'def': r(b[2 + n + i], 3),
            'proj': r(sum(ps) / len(ps), 1), 'proj_lo': r(quantile(ps, 0.1), 0), 'proj_hi': r(quantile(ps, 0.9), 0),
            'zones': [round(sum(pc[p - 1] for p in range(z[0], z[1] + 1)) / sims, 3) for z in zones],
            'pos_dist': [round(c / sims, 4) for c in pc],
            'xpts': r(sum(3 * w_ + 1.5 * t_ for w_, t_ in xp_games[t]), 1),
            'xpts_int': list(points_interval(xp_games[t])) if xp_games[t] else [None, None],
        })
        table[-1]['luck'] = r(table[-1]['pts'] - table[-1]['xpts'], 1) if table[-1]['xpts'] is not None else None

    # --- HV71: sammanfattning med osäkerhet
    hvt = T[hv]
    boot = []
    if hv_games:
        for _ in range(2000):
            smp = [rng.choice(hv_games) for _ in hv_games]
            f, a_ = sum(x['xgf5'] for x in smp), sum(x['xga5'] for x in smp)
            c1, c2 = sum(x['cf5'] for x in smp), sum(x['ca5'] for x in smp)
            boot.append((100 * f / (f + a_) if f + a_ else 50, 100 * c1 / (c1 + c2) if c1 + c2 else 50))
    ci = lambda j: [r(quantile([x[j] for x in boot], 0.05), 1), r(quantile([x[j] for x in boot], 0.95), 1)] if boot else [None, None]  # noqa: E731
    sh_ci = wilson(int(hvt['gf5']), int(hvt['sf5']))
    sv_ci = wilson(int(hvt['sa5'] - hvt['ga5']), int(hvt['sa5']))
    lg_sh = sum(T[t]['gf5'] for t in teams) / max(1, sum(T[t]['sf5'] for t in teams))

    # förväntad PDO om HV71 hade ligasnittets skott- och räddningsprocent
    rolling = []
    W = CONFIG['rolling']
    for i in range(len(hv_games)):
        win = hv_games[max(0, i - W + 1):i + 1]
        f5, a5 = sum(x['xgf5'] for x in win), sum(x['xga5'] for x in win)
        gf_, ga_ = sum(x['gf5'] for x in win), sum(x['ga5'] for x in win)
        cf_, ca_ = sum(x['cf5'] for x in win), sum(x['ca5'] for x in win)
        rolling.append({'n': i + 1, 'date': hv_games[i]['date'], 'xgfp5': pct(f5, f5 + a5), 'gfp5': pct(gf_, gf_ + ga_),
                        'cfp5': pct(cf_, cf_ + ca_), 'w': len(win)})

    pl_out = []
    for pid, p in players.items():
        pl_out.append({'name': p['name'], 'gp': len(p['games']), 'g': p['g'], 'a': p['a1'] + p['a2'], 'a1': p['a1'],
                       'pts': p['g'] + p['a1'] + p['a2'], 'sog': p['s'], 'cf': p['c'], 'ff': p['f'],
                       'ixg': r(p['ixg']), 'gax': r(p['g_ne'] - p['ixg']), 'ppg': p['pp_g'],
                       'shp': pct(p['g_ne'], p['s']), 'xg_per_shot': r(p['ixg'] / p['f'], 3) if p['f'] else None})
    pl_out.sort(key=lambda p: (-p['ixg'], -p['pts']))
    lg_sv = 1 - sum(T[t]['ga'] for t in teams) / max(1, sum(T[t]['sa'] for t in teams))
    gk_out = []
    for pid, p in goalies.items():
        lo, hi = wilson(p['sa'] - p['ga'], p['sa'])
        gk_out.append({'name': p['name'], 'gp': len(p['games']), 'sa': p['sa'], 'ga': p['ga'],
                       'svp': pct(p['sa'] - p['ga'], p['sa']), 'svp_ci': [lo, hi], 'xga': r(p['xga'], 1),
                       'gsax': r(p['xga'] - p['ga'], 1), 'gsax5': r(p['xga5'] - p['ga5'], 1),
                       'gsax_per60': r((p['xga'] - p['ga']) / len(p['games']), 2) if p['games'] else None})
    gk_out.sort(key=lambda p: -p['sa'])

    hvrow = next(x for x in table if x['hv'])
    summary = {
        'gp': int(hvt['gp']), 'pts': int(hvt['pts']), 'pos': hvrow['pos'],
        'gf': int(hvt['gf']), 'ga': int(hvt['ga']), 'xgf': r(hvt['xgf'], 1), 'xga': r(hvt['xga'], 1),
        'xgfp5': league[hv]['xgfp5'], 'xgfp5_ci': ci(0), 'cfp5': league[hv]['cfp5'], 'cfp5_ci': ci(1),
        'ffp5': league[hv]['ffp5'], 'xgfp': league[hv]['xgfp'], 'gfp': league[hv]['gfp'],
        'sh5': league[hv]['sh5'], 'sh5_ci': list(sh_ci), 'sv5': league[hv]['sv5'], 'sv5_ci': list(sv_ci),
        'pdo5': league[hv]['pdo5'], 'ppp': league[hv]['ppp'], 'pkp': league[hv]['pkp'],
        'gf5': int(hvt['gf5']), 'ga5': int(hvt['ga5']), 'xgf5': r(hvt['xgf5'], 1), 'xga5': r(hvt['xga5'], 1),
        'gsax': r(sum((g['xga'] - g['ga']) for g in goalies.values()), 1),
        'finishing': r(sum(p['g_ne'] for p in players.values()) - sum(p['ixg'] for p in players.values()), 1),
        'lg_sh5': r(100 * lg_sh, 1), 'lg_sv': r(100 * lg_sv, 1),
        'ranks': {k: v.get(hv) for k, v in ranks.items()},
        'att': hvrow['att'], 'def': hvrow['def'],
    }

    upcoming = []
    for g in sorted(remaining, key=lambda g: g['start'] or ''):
        if hv in (g['home']['uuid'], g['away']['uuid']):
            h, a = idx[g['home']['uuid']], idx[g['away']['uuid']]
            lh = math.exp(b[0] + b[1] + b[2 + h] - b[2 + n + a])
            la = math.exp(b[0] + b[2 + a] - b[2 + n + h])
            # sannolikhet via Poisson (60 min), oavgjort delas efter styrka
            pw = pt = 0.0
            for i in range(15):
                for j in range(15):
                    p = math.exp(-lh) * lh ** i / math.factorial(i) * math.exp(-la) * la ** j / math.factorial(j)
                    if i > j:
                        pw += p
                    elif i == j:
                        pt += p
            p_home = pw + pt * lh / (lh + la)
            is_home = g['home']['uuid'] == hv
            opp = g['away'] if is_home else g['home']
            upcoming.append({'uuid': g['uuid'], 'opp_uuid': opp['uuid'], 'date': g['start'][:16].replace('T', ' '), 'iso': g['start'], 'home': is_home, 'opp': opp['name'],
                             'p_win': round(p_home if is_home else 1 - p_home, 3), 'p_ot': round(pt, 3),
                             'xg_hv': r(lh if is_home else la), 'xg_opp': r(la if is_home else lh)})
            if len(upcoming) >= 5:
                break

    out = {
        'updated': dt.datetime.now(dt.timezone.utc).isoformat(timespec='minutes'),
        'season': cur['label'], 'team': teams_ref[hv]['long'] or teams_ref[hv]['name'],
        'games_played_league': len(played), 'games_total_league': len(games),
        'zones': CONFIG['zones'], 'sims': CONFIG['sims'], 'skipped_games': len(SKIPPED),
        'model': {
            'features': FEATURES, 'coef': [r(c, 4) for c in coef],
            'prior': {'seasons': [s['label'] for s in seasons[1:]], 'games': train_games, **(train_eval or {})},
            'test': model_eval, 'ps_xg': r(ps_xg, 3), 'base_rate': r(base_rate, 4),
            'mode': xg_mode, 'folds': CONFIG['folds'], 'prior_on_current': prior_on_current,
            'sog_match': {'games': pp_check[0], 'exact': pp_check[1]},
            'rebound_sec': CONFIG['rebound_sec'],
        },
        'ratings': {'home_adv': r(math.exp(b[1]), 3), 'mu': r(math.exp(b[0]), 3), 'prior_sd': CONFIG['prior_sd'],
                    'goal_weight': CONFIG['goal_weight']},
        'table': table, 'shotzones': shotzones, 'special': special,
        'net': {'league': net['league'], 'hv': net['team'][hv]},
        'hv': {
            'summary': summary, 'games': hv_games, 'rolling': rolling, 'upcoming': upcoming,
            'players': pl_out, 'goalies': gk_out, 'events': events, 'names': names, 'pens': pens,
        },
    }
    # --- "Det stack ut" per HV71-match (matchsidan och efter-inlägget)
    try:
        import stackut
        stackut.add(out['hv'])
    except Exception as e:  # noqa: BLE001
        log('Det stack ut kunde inte räknas:', type(e).__name__, e)

    # --- Efter-inlägg för nya HV71-matcher (jämför med förra körningens statistik)
    try:
        with open(os.path.join(ROOT, CONFIG['out_file']), encoding='utf-8') as f:
            old_out = json.load(f)
    except Exception:  # noqa: BLE001
        old_out = None
    try:
        import aftermatch
        aftermatch.run(out, old_out, os.path.join(ROOT, 'data', 'posts.json'), log)
    except Exception as e:  # noqa: BLE001
        log('Efter-inlägget kunde inte skapas:', type(e).__name__, e)

    # --- Målvaktssidan: data/hv71/goalies.json (alla SHL:s målvakter, hela säsongen)
    try:
        write_goalies(out, goalies_all, net, hv, os.path.join(ROOT, 'data', 'hv71', 'goalies.json'))
    except Exception as e:  # noqa: BLE001
        log('Målvaktssidan kunde inte byggas:', type(e).__name__, e)

    # --- Spelarsidan: data/hv71/players.json (istid, ixG, mål på isen, målvakter per match)
    try:
        import players as players_mod
        players_mod.run(sys.modules[__name__], {'season_code': cur['code'], 'games': hv_ctx_games, 'net': net,
                                                     'league': [{'g': g, 'att': att_by_game[g['uuid']]} for g in played if g['uuid'] in att_by_game]}, out, log)
    except Exception as e:  # noqa: BLE001  (statistiksidan ska uppdateras även om spelarsidan strular)
        log('Spelarsidan kunde inte byggas:', type(e).__name__, e)

    # --- Inför nästa match: inlägg i data/posts.json (efter spelarsidan, så att senaste matchens spelarstatistik finns)
    try:
        import matchup
        ctx = {'team_games': team_games, 'players': players_all, 'goalies': goalies_all, 'starters': starters,
               'teams_ref': teams_ref, 'hv': hv, 'net': net, 'get': get, 'root': ROOT, 'season_code': cur['code']}
        matchup.run(out, ctx, os.path.join(ROOT, 'data', 'posts.json'), log)
    except Exception as e:  # noqa: BLE001  (statistiken ska uppdateras även om inlägget strular)
        log('Inför-inlägget kunde inte skapas:', type(e).__name__, e)

    # --- Domarsidan: data/hv71/domare.json ur hockeydata (bara i morgonkörningen hemma, där databasen finns)
    try:
        import referees
        referees.run(ROOT, log)
    except Exception as e:  # noqa: BLE001  (statistiken ska uppdateras även om domarsidan strular)
        log('Domarsidan kunde inte byggas:', type(e).__name__, e)

    # --- Datorsidan /hv71/data/: data/hv71/databas.json (hela SHL match för match). Efter domarsidan, vars utvisningar används
    try:
        import databas
        databas.run(sys.modules[__name__], {'season_code': cur['code'], 'teams_ref': teams_ref, 'T': T,
                                            'left': [[g['uuid'], g['start'], g['home']['code'], g['away']['code']]
                                                     for g in sorted(remaining, key=lambda g: g['start'] or '')],
                                            'league': [{'g': g, 'att': att_by_game[g['uuid']]} for g in played if g['uuid'] in att_by_game]}, out, log)
    except Exception as e:  # noqa: BLE001  (statistiken ska uppdateras även om datorsidan strular)
        log('Datorsidan kunde inte byggas:', type(e).__name__, e)

    # skriv bara om något faktiskt ändrats (annars blir det en commit per körning i onödan)
    path = os.path.join(ROOT, CONFIG['out_file'])
    try:
        with open(path, encoding='utf-8') as f:
            old = json.load(f)
        old.pop('updated', None)
        same = json.loads(json.dumps({k: v for k, v in out.items() if k != 'updated'}, ensure_ascii=False)) == old
    except Exception:  # noqa: BLE001
        same = False
    if same:
        log('Inga förändringar i statistiken.')
        return
    save_json(path, out)
    log('Klart:', CONFIG['out_file'], f'({len(hv_games)} HV71-matcher, {len(eval_y)} skott i testet)')
    if model_eval:
        log(f"xG test: logloss {model_eval['logloss']} (bas {model_eval['logloss_base']}), AUC {model_eval['auc']}")


if __name__ == '__main__':
    if '--live' in sys.argv:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import live
        live.run(sys.modules[__name__])
    else:
        main()
