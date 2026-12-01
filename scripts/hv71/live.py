"""
Periodkoll under HV71-matcher: python scripts/hv71/build.py --live

Körs var tionde minut på matchkvällar av .github/workflows/hv71-live.yml.
1. Läser HV71:s kommande matcher ur stats.json (SHL:s spelschema). Pågår ingen
   HV71-match avslutas körningen direkt, utan att något hämtas från shl.se.
2. Under en match: hämtar matchens händelser. När en ny period är avslutad skrivs
   inlägget "HV71–X 1–0 efter 1:a perioden" och data/hv71/live.json (rutan på sidan).
3. När matchen är slut körs hela statistiken om, och efter-inlägget skrivs (aftermatch.py).
"""
import datetime as dt
import json
import math
import os

import postio as P

ORD = ['1:a', '2:a', '3:e']


def load_json(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:  # noqa: BLE001
        return None


def write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, separators=(',', ':'))
    os.replace(tmp, path)


def win_prob(stats, up, hv_g, opp_g, remaining):
    """Chans att HV71 vinner härifrån: Poisson för resten av matchen med lagens styrka."""
    t = {r['uuid']: r for r in stats['table']}
    hv = next(r for r in stats['table'] if r['hv'])
    op = t.get(up['opp_uuid'])
    if not op:
        return None
    mu, ha = stats['ratings']['mu'], stats['ratings']['home_adv']
    if up['home']:
        lh = mu * ha * math.exp(hv['att'] - op['def'])
        lo = mu * math.exp(op['att'] - hv['def'])
    else:
        lh = mu * math.exp(hv['att'] - op['def'])
        lo = mu * ha * math.exp(op['att'] - hv['def'])
    f = remaining / 3600
    a, b = lh * f, lo * f
    pw = pt = 0.0
    for i in range(12):
        for j in range(12):
            p = math.exp(-a) * a ** i / math.factorial(i) * math.exp(-b) * b ** j / math.factorial(j)
            d = (hv_g + i) - (opp_g + j)
            if d > 0:
                pw += p
            elif d == 0:
                pt += p
    return pw + pt * lh / (lh + lo)


def summarize(B, stats, up, ev, done):
    side = 'h' if up['home'] else 'a'
    g = {'uuid': up['uuid'], 'data': {'ev': ev}}
    att = B.build_attempts(g)
    coef, ps_xg = stats['model']['coef'], stats['model']['ps_xg']
    periods, goals = [], []
    for p in range(1, done + 1):
        periods.append({'p': p, 'hv_g': 0, 'opp_g': 0, 'hv_xg': 0.0, 'opp_xg': 0.0, 'hv_sog': 0, 'opp_sog': 0})
    for a in att:
        if a['p'] > done or a['p'] > 4:
            continue
        xg = ps_xg if a['ps'] else B.predict(coef, a) if B.model_shot(a) else 0.0
        me = a['side'] == side
        row = periods[a['p'] - 1]
        k = 'hv_' if me else 'opp_'
        row[k + 'xg'] += xg
        row[k + 'sog'] += a['on_goal']
        row[k + 'g'] += a['goal']
        if a['goal']:
            goals.append({'t': a['T'], 'hv': me, 'name': a['pn'] if me else None,
                          'ass': [n for _, n in a['as'][:2]] if me else [], 'xg': round(xg, 3),
                          'st': a['st'], 'en': a['en']})
    for r in periods:
        r['hv_xg'], r['opp_xg'] = round(r['hv_xg'], 2), round(r['opp_xg'], 2)
    hv_g = sum(r['hv_g'] for r in periods)
    opp_g = sum(r['opp_g'] for r in periods)
    remaining = max(0, 3600 - done * 1200)
    pnow = win_prob(stats, up, hv_g, opp_g, remaining)
    return {'periods': periods, 'goals': goals, 'score': [hv_g, opp_g], 'p_win_now': None if pnow is None else round(pnow, 3),
            'xg': [round(sum(r['hv_xg'] for r in periods), 2), round(sum(r['opp_xg'] for r in periods), 2)],
            'sog': [sum(r['hv_sog'] for r in periods), sum(r['opp_sog'] for r in periods)]}


def post_text(up, s, done):
    opp = up['opp']
    hv_g, opp_g = s['score']
    where = 'hemma' if up['home'] else 'borta'
    when = f'Efter {ORD[done - 1]} perioden'
    if hv_g > opp_g:
        lead = f'{when} leder HV71 med {hv_g}–{opp_g} {where} mot {opp}.'
    elif hv_g < opp_g:
        lead = f'{when} ligger HV71 under med {hv_g}–{opp_g} {where} mot {opp}.'
    else:
        lead = f'{when} står det {hv_g}–{opp_g} mellan HV71 och {opp}.'
    L = [lead, '']
    L.append('## Perioderna')
    for r in s['periods']:
        L.append(f'- **{ORD[r["p"] - 1]} perioden:** mål {r["hv_g"]}–{r["opp_g"]}, chanser (xG) '
                 f'{P.sv(r["hv_xg"])}–{P.sv(r["opp_xg"])}, skott {r["hv_sog"]}–{r["opp_sog"]}')
    if len(s['periods']) > 1:
        L.append(f'- **Hittills:** chanser (xG) {P.sv(s["xg"][0])}–{P.sv(s["xg"][1])}, skott {s["sog"][0]}–{s["sog"][1]}')
    L.append('')
    if s['goals']:
        L.append('## Målen')
        for gl in sorted(s['goals'], key=lambda x: x['t']):
            p = min(3, (gl['t'] - 1) // 1200 + 1)
            rel = gl['t'] - (p - 1) * 1200
            st = ' i powerplay' if gl['st'] == 'PP' else ' i boxplay' if gl['st'] == 'SH' else ''
            if gl['hv']:
                ass = f' ({", ".join(gl["ass"])})' if gl['ass'] else ''
                L.append(f'- {rel // 60:02d}:{rel % 60:02d} i {ORD[p - 1]} perioden **HV71:** {gl["name"]}{ass}. xG {P.sv(gl["xg"], 2)}{st}')
            else:
                L.append(f'- {rel // 60:02d}:{rel % 60:02d} i {ORD[p - 1]} perioden **{opp}.** xG {P.sv(gl["xg"], 2)}{st}')
        L.append('')
    if s['p_win_now'] is not None:
        L.append('## Vinstchans just nu')
        L.append(f'HV71 vinner i {P.pct(s["p_win_now"])} av fallen härifrån, räknat på ställningen, tiden som är kvar '
                 f'och lagens styrka. Före matchen var det {P.pct(up["p_win"])}.')
        L.append('')
    d, xd = hv_g - opp_g, s['xg'][0] - s['xg'][1]
    if d > 0:
        read = 'HV71 leder men har haft färre chanser. Ledningen är skörare än den ser ut.' if xd < -0.3 else 'HV71 leder och har spelet med sig. Bra läge.'
    elif d < 0:
        read = 'HV71 ligger under men har skapat mer. Fortsätter det så brukar målen komma.' if xd > 0.3 else f'{opp} leder och har haft minst lika mycket av spelet. Det krävs en förändring.'
    else:
        read = ('Oavgjort, men HV71 har haft mer av chanserna.' if xd > 0.3 else
                f'Oavgjort, men {opp} har haft mer av chanserna.' if xd < -0.3 else 'Jämnt både på tavlan och i chanserna.')
    L.append('## Så läser du det')
    L.append(read)
    L.append('')
    L.append('*Inlägget uppdateras automatiskt efter varje period och blir en hel sammanfattning när matchen är slut. '
             f'Siffrorna är framräknade ur SHL:s matchdata. [Mer statistik]({P.SITE}).*')
    hs, as_ = (hv_g, opp_g) if up['home'] else (opp_g, hv_g)
    title = f'{P.match_title(up["home"], opp, hs, as_)} {when[0].lower() + when[1:]}'
    return title, '\n'.join(L).replace(' %', ' %')


def write_period(B, stats, up, ev, done, root, log, state):
    s = summarize(B, stats, up, ev, done)
    posts_path = os.path.join(root, 'data', 'posts.json')
    pid = 'hv71-match-' + up['uuid']
    existing = next((x for x in P.load(posts_path) if x.get('id') == pid), None)
    title, text = post_text(up, s, done)
    if existing and (P.hand_edited(existing) or (existing.get('auto') or {}).get('stage') == 'final'):
        log('Periodkoll: inlägget rörs inte (handredigerat eller redan klart)')
    else:
        date = dt.datetime.fromisoformat(up['iso'].replace('Z', '+00:00')).astimezone(P.TZ).date().isoformat()
        P.save(posts_path, {'id': pid, 'kind': 'inlagg', 'tags': ['HV71'], 'title': title, 'date': date, 'text': text,
                            'auto': {'game': up['uuid'], 'stage': f'p{done}', 'hash': P.digest(text)}})
        log(f'Periodkoll: skrev "{title}"')
    live = {'game': up['uuid'], 'home': up['home'], 'opp': up['opp'], 'iso': up['iso'], 'status': 'live',
            'periods_done': done, 'pre_p_win': up['p_win'], 'post_id': pid,
            'updated': dt.datetime.now(dt.timezone.utc).isoformat(timespec='minutes'), **s}
    write_json(os.path.join(root, 'data', 'hv71', 'live.json'), live)
    return live


def run(B):
    root = B.ROOT
    stats = load_json(os.path.join(root, B.CONFIG['out_file']))
    if not stats:
        B.log('Periodkoll: ingen statistik än')
        return
    live_path = os.path.join(root, 'data', 'hv71', 'live.json')
    state = load_json(live_path) or {}
    now = dt.datetime.now(dt.timezone.utc)

    def started(u):
        return dt.datetime.fromisoformat(u['iso'].replace('Z', '+00:00'))
    cands = [u for u in stats['hv'].get('upcoming', [])
             if started(u) - dt.timedelta(minutes=10) <= now <= started(u) + dt.timedelta(hours=4, minutes=30)]
    if not cands:
        B.log('Periodkoll: ingen HV71-match pågår')
        return
    up = cands[0]
    if state.get('game') == up['uuid'] and state.get('status') == 'final':
        B.log('Periodkoll: matchen är redan klar')
        return

    series, regular, seasons = B.seasons_info()
    sched = B.schedule(seasons[0]['uuid'], series, regular)
    g = next((x for x in sched if x['uuid'] == up['uuid']), None)
    if not g or g['state'] == 'pre-game':
        B.log('Periodkoll: matchen har inte börjat')
        return

    if g['state'] == 'post-game':
        B.log('Periodkoll: matchen är slut, kör hela statistiken')
        B.main()
        hv_s, op_s = (g['hs'], g['as']) if up['home'] else (g['as'], g['hs'])
        write_json(live_path, {**{k: v for k, v in state.items() if state.get('game') == up['uuid']},
                               'game': up['uuid'], 'home': up['home'], 'opp': up['opp'], 'iso': up['iso'],
                               'status': 'final', 'score': [hv_s, op_s], 'post_id': 'hv71-match-' + up['uuid'],
                               'updated': now.isoformat(timespec='minutes')})
        return

    raw = B.get(f'/gameday/play-by-play/{up["uuid"]}') or []
    done = 0
    for e in raw:
        if e.get('type') == 'period' and e.get('finished'):
            done = max(done, B.period(e.get('period')))
    if done >= 3 and g['state'] != 'post-game':
        done = 3                      # övertid och straffar: vänta på slutresultatet
    if done == 0:
        B.log('Periodkoll: första perioden pågår')
        return
    if state.get('game') == up['uuid'] and state.get('periods_done', 0) >= done:
        B.log(f'Periodkoll: inget nytt (period {done} redan skriven)')
        return
    write_period(B, stats, up, B.compact_pbp(raw), done, root, B.log, state)
