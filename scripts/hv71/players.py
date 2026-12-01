#!/usr/bin/env python3
"""
HV71 i siffror – spelarsidan. Skriver data/hv71/players.json åt henrikb.se/hv71/spelare/.

Anropas av build.py efter att skotten fått sin xG. Bara Pythons standardbibliotek.

Källor per HV71-match (sparas i data/hv71/cache/<säsong>/spelare/, hämtas bara en gång):
  - gameday/player-stats/{match}   istid (TOI), femma, position, tacklingar, blockerade skott, tekningar
  - gameday/play-by-play/{match}   vilka spelare som var på isen vid varje MÅL (pop/nep)

Det SHL inte ger (kontrollerat dec 2026): spelare på isen vid vanliga skott, byten och istid
per period eller spelläge. Därför räknas inga skott- eller xG-mått "på isen", bara mål.

Allt som beror på urvalet (filter, intervall, form) räknas i webbläsaren ur matchloggarna här.
"""
import json
import os

REFETCH_HOURS = 36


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
    """Spelarstatistik + spelare på isen vid mål för en HV71-match, via cachen."""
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
            return json.load(f)
    ps = B.get(f'/gameday/player-stats/{gid}') or {}
    pbp = B.get(f'/gameday/play-by-play/{gid}') or []
    data = {'sk': {}, 'gk': {}, 'goals': []}
    for side, key in (('h', 'homeTeamValue'), ('a', 'awayTeamValue')):
        names = (ps.get('players') or {}).get(key) or {}
        gnames = (ps.get('goalkeepers') or {}).get(key) or {}
        rows = []
        for r in (ps.get('stats') or {}).get(key) or []:
            info = r.get('info') or {}
            if info.get('period', 0) != 0:
                continue
            pid = str(info.get('playerId'))
            rows.append({'pid': pid, 'name': (names.get(pid) or {}).get('fullName', ''), 'pos': r.get('POS'),
                         'line': num(r.get('LINE')), 'toi': toi_sec(r.get('TOI')), 'g': num(r.get('G')),
                         'a': num(r.get('A')), 'sog': num(r.get('SOG')), 'pim': num(r.get('PIM')),
                         'pop': num(r.get('POP')), 'nep': num(r.get('NEP')), 'hits': num(r.get('Hits')),
                         'bks': num(r.get('BkS')), 'fow': num(r.get('FOW')), 'fol': num(r.get('FOL'))})
        data['sk'][side] = rows
        data['gk'][side] = [{'pid': str((r.get('info') or {}).get('playerId')),
                             'name': (gnames.get(str((r.get('info') or {}).get('playerId'))) or {}).get('fullName', '')}
                            for r in (ps.get('gkStats') or {}).get(key) or [] if (r.get('info') or {}).get('period', 0) == 0]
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
    out = {}
    for x in rows:
        out[(x['info'].get('fullName') or '').strip()] = {
            'gp': int(x.get('GP') or 0), 'toi': toi_sec(x.get('TOI_GP')),
            'pp': toi_sec(x.get('PPTOI_GP')), 'sh': toi_sec(x.get('SHTOI_GP'))}
    return out


def goalie_toi(ev, side):
    """Sekunder i mål per målvakt, ur målvaktshändelserna (in/ut, även uttagen målvakt)."""
    end = max([e['T'] for e in ev] + [3600])
    if any(e['k'] == 'K' and e['p'] == 4 for e in ev) or any(e['p'] == 4 for e in ev if e['k'] in ('S', 'G')):
        end = max(end, 3600)
    ks = sorted([e for e in ev if e['k'] == 'K' and e['s'] == side], key=lambda e: (e['T'], e['in']))
    out, cur, since = {}, None, 0
    for e in ks:
        if cur is not None:
            out[cur] = out.get(cur, 0) + max(0, e['T'] - since)
        cur, since = (e['pid'] if e['in'] else None), e['T']
    if cur is not None:
        out[cur] = out.get(cur, 0) + max(0, end - since)
    return out


def run(B, hv_ctx, out, log):
    season = out['season']
    season_code = hv_ctx['season_code']
    games, skaters, goalies = [], {}, {}
    missing = 0
    for gi, gm in enumerate(hv_ctx['games']):
        g, att, side = gm['g'], gm['att'], gm['side']
        hvg = out['hv']['games'][gi]
        games.append({'date': hvg['date'], 'uuid': hvg['uuid'], 'opp': hvg['opp'], 'home': hvg['home'], 'res': hvg['res'],
                      'gf': hvg['gf'], 'ga': hvg['ga'], 'gf5': hvg['gf5'], 'ga5': hvg['ga5'], 'toi_ok': None})
        try:
            pd = fetch_game(B, season_code, g['uuid'], g['start'], log)
        except Exception as e:  # noqa: BLE001
            log('  spelardata kunde inte hämtas', g['uuid'], e)
            pd = None
        if not pd:
            missing += 1
            continue
        rows = pd['sk'].get(side) or []
        tot = sum(r['toi'] for r in rows)
        games[-1]['toi_ok'] = abs(tot - 300 * 60) <= 15 * 60 or tot > 300 * 60   # ÖT och tom kasse ger mer, aldrig mycket mindre
        games[-1]['toi_sum'] = round(tot / 60, 1)

        # Varje HV71-skott: spelare, xG, mål, spelläge
        per = {}
        for a in att:
            if a['side'] != side:
                continue
            if a['pid']:
                p = per.setdefault(str(a['pid']), {'c': 0, 'sog': 0, 'ixg': 0.0, 'ixg5': 0.0, 'g': 0, 'g5': 0, 'gx': 0, 'a1': 0, 'a2': 0, 'xs': []})
                p['c'] += 1
                p['sog'] += a['on_goal']
                p['ixg'] += a['xg']
                if a['st'] == '5v5' and not a['en']:
                    p['ixg5'] += a['xg']
                if a['goal']:
                    p['g'] += 1
                    p['g5'] += a['st'] == '5v5' and not a['en']
                if not a['ps'] and not a['en'] and a['xg'] > 0:
                    p['xs'].append(round(a['xg'], 3))
                    p['gx'] += a['goal']
            if a['goal']:
                for i, (pid, _pn) in enumerate(a['as'][:2]):
                    if pid:
                        p = per.setdefault(str(pid), {'c': 0, 'sog': 0, 'ixg': 0.0, 'ixg5': 0.0, 'g': 0, 'g5': 0, 'gx': 0, 'a1': 0, 'a2': 0, 'xs': []})
                        p['a1' if i == 0 else 'a2'] += 1
        # Spelläge för varje mål (för mål på isen i 5 mot 5)
        state = {}
        for a in att:
            if a['goal']:
                state[(a['p'], a['T'] - (a['p'] - 1) * 1200, a['side'])] = '5v5' if (a['st'] == '5v5' and not a['en']) else a['st']
        onice = {}
        for gl in pd['goals']:
            if gl['p'] >= 5 or gl['p'] <= 0:   # straffläggning (ibland som "period 0")
                continue
            st5 = state.get((gl['p'], gl['t'], gl['s'])) == '5v5'
            hv_scored = gl['s'] == side
            for pid in (gl['pop'] if hv_scored else gl['nep']):
                o = onice.setdefault(pid, [0, 0, 0, 0])   # gf, ga, gf5, ga5
                o[0 if hv_scored else 1] += 1
                if st5:
                    o[2 if hv_scored else 3] += 1

        # Kontroller: varje mål i skottlistan ska ha en rad med spelare på isen (3–6 spelare inkl. målvakt),
        # och varje spelares mål ska stämma med SHL:s egen spelarstatistik.
        # (SHL:s POP/NEP följer plus/minus-reglerna och jämförs därför inte.)
        keys = {(gl['p'], gl['t'], gl['s']) for gl in pd['goals'] if gl['p'] < 5 and 3 <= len(gl['pop']) <= 7}
        games[-1]['chk'] = {
            'goals_without_onice': sum(1 for k in state if k not in keys),
            'goal_mismatch': sum(1 for r in rows if r['pos'] != 'GK' and r['g'] != per.get(r['pid'], {}).get('g', 0)),
        }
        for r in rows:
            if r['pos'] == 'GK' or r['toi'] <= 0:
                continue
            pid = r['pid']
            s = skaters.setdefault(pid, {'pid': pid, 'name': r['name'], 'pos': {}, 'log': []})
            s['pos'][r['pos']] = s['pos'].get(r['pos'], 0) + 1
            if r['name']:
                s['name'] = r['name']
            p = per.get(pid, {})
            o = onice.get(pid, [0, 0, 0, 0])
            # [match, istid (s), femma, mål, a1, a2, skottförsök, skott på mål, ixG, ixG 5v5, mål 5v5,
            #  mål för på isen, mål emot på isen, MF 5v5, ME 5v5, tacklingar, blockerade, tekn vunna, tekn förlorade, utv.min,
            #  skottens xG (utan straffar och tom kasse), mål på just de skotten]
            s['log'].append([gi, r['toi'], r['line'], p.get('g', 0), p.get('a1', 0), p.get('a2', 0), p.get('c', 0),
                             p.get('sog', 0), round(p.get('ixg', 0.0), 3), round(p.get('ixg5', 0.0), 3), p.get('g5', 0),
                             o[0], o[1], o[2], o[3], r['hits'], r['bks'], r['fow'], r['fol'], r['pim'], p.get('xs', []), p.get('gx', 0)])

        # Målvakter: istid ur målvaktsbytena, skott och xG emot ur skotten
        gtoi = goalie_toi(g['data']['ev'], side)
        gnames = {x['pid']: x['name'] for x in pd['gk'].get(side) or []}
        gstat = {}
        for a in att:
            if a['side'] == side or a['en'] or a['blocked'] or a['ps']:
                continue
            gk = a['gk']
            if not gk or gk[0] == '?':
                continue
            x = gstat.setdefault(str(gk[0]), {'fa': 0, 'sa': 0, 'ga': 0, 'xga': 0.0, 'var': 0.0, 'sa5': 0, 'ga5': 0, 'xga5': 0.0, 'var5': 0.0})
            x['fa'] += 1
            x['sa'] += a['on_goal']
            x['ga'] += a['goal']
            x['xga'] += a['xg']
            x['var'] += a['xg'] * (1 - a['xg'])
            if a['st'] == '5v5':
                x['sa5'] += a['on_goal']
                x['ga5'] += a['goal']
                x['xga5'] += a['xg']
                x['var5'] += a['xg'] * (1 - a['xg'])
        for pid in set(gtoi) | set(gstat):
            pid = str(pid)
            t = gtoi.get(pid) or gtoi.get(int(pid) if pid.isdigit() else pid) or 0
            x = gstat.get(pid, {'fa': 0, 'sa': 0, 'ga': 0, 'xga': 0.0, 'var': 0.0, 'sa5': 0, 'ga5': 0, 'xga5': 0.0, 'var5': 0.0})
            if t <= 0 and x['fa'] == 0:
                continue
            gname = gnames.get(pid) or next((a['gk'][1] for a in att if a['gk'] and str(a['gk'][0]) == pid), '')
            k = goalies.setdefault(pid, {'pid': pid, 'name': gname, 'log': []})
            # [match, istid (s), skott ej blockerade, skott på mål, insläppta, xG emot, varians, SoG 5v5, insl 5v5, xG 5v5, varians 5v5]
            k['log'].append([gi, t, x['fa'], x['sa'], x['ga'], round(x['xga'], 3), round(x['var'], 3),
                             x['sa5'], x['ga5'], round(x['xga5'], 3), round(x['var5'], 3)])

    season_toi = fetch_season_toi(B, len(games), log)
    sk_out = []
    for s in skaters.values():
        pos = max(s['pos'], key=s['pos'].get)
        row = {'pid': s['pid'], 'name': s['name'], 'pos': pos, 'grp': 'D' if pos in ('LD', 'RD', 'D') else 'F', 'log': s['log']}
        if s['name'] in season_toi:
            row['season'] = season_toi[s['name']]
        sk_out.append(row)
    sk_out.sort(key=lambda s: -sum(x[1] for x in s['log']))
    gk_out = sorted(goalies.values(), key=lambda k: -sum(x[1] for x in k['log']))
    res = {
        'updated': out['updated'], 'season': season, 'team': out['team'],
        'games': games, 'skaters': sk_out, 'goalies': gk_out, 'missing_games': missing,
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
    log(f'Spelarsidan: {len(sk_out)} utespelare, {len(gk_out)} målvakter, {len(games)} matcher ({missing} utan spelardata)')
