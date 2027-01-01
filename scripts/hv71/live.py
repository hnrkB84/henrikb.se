"""
LIVE under HV71-matcher: python scripts/hv71/build.py --live

Körs var tionde minut på matchkvällar av .github/workflows/hv71-live.yml.

- data/hv71/live.json: kvällens match i samma radformat som stats.json (skott, utvisningar,
  powerplay), så att sidan henrikb.se/hv71/live/ kan rita skottkartan och välja period.
- Ett kort inlägg (id hv71-match-<match>):
  1. Från tre timmar före nedsläpp: "LIVE: HV71–X, nedsläpp 19.00", länk till inför-inlägget
     och till live-sidan.
  2. Efter varje period: rubriken får ställningen, en mening om läget och länken.
  3. Övertid och straffar väntar på slutresultatet.
  4. När matchen är slut körs hela statistiken om och aftermatch.py skriver efter-inlägget.

Utanför fönstret (tre timmar före till fyra och en halv timme efter nedsläpp)
avslutas körningen direkt, utan att något hämtas från shl.se.
Inlägg som ändrats för hand i adminsidan rörs aldrig.
"""
import datetime as dt
import json
import math
import os

import postio as P
from gr import GR

CORSI_MIN = 90   # så länge efter slutsignal söks skottförsök per spelare

ORD = ['1:a', '2:a', '3:e']
NB = ' '
LIVE_URL = P.SITE + 'live/'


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


def kickoff(up):
    return dt.datetime.fromisoformat(up['iso'].replace('Z', '+00:00'))


def hhmm(t):
    return t.astimezone(P.TZ).strftime('%H.%M')


def num(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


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


def faceoffs(ps, side):
    """Vunna tekningar per lag ur SHL:s spelarstatistik (hela matchen). None om det saknas."""
    out = []
    for s_ in (side, 'a' if side == 'h' else 'h'):
        key = 'homeTeamValue' if s_ == 'h' else 'awayTeamValue'
        rows = [r for r in ((ps or {}).get('stats') or {}).get(key) or [] if (r.get('info') or {}).get('period', 0) == 0]
        out.append(sum(num(r.get('FOW')) for r in rows))
    return out if sum(out) > 0 else None


def player_rows(ps, side, done):
    """HV71:s spelare hittills: [pid, nr, namn, pos, istid (s), mål, assist, skott på mål, tekn. vunna, förlorade, tackl., utv.min].
    None om SHL inte fyllt i istiden än, eller om den uppenbart släpar (mindre än 80 % av spelad tid)."""
    from players import toi_sec
    key = 'homeTeamValue' if side == 'h' else 'awayTeamValue'
    names = ((ps or {}).get('players') or {}).get(key) or {}
    out = []
    for r in ((ps or {}).get('stats') or {}).get(key) or []:
        info = r.get('info') or {}
        if info.get('period', 0) != 0:
            continue
        pid = str(info.get('playerId'))
        toi = toi_sec(r.get('TOI')) or 0
        if toi <= 0:
            continue
        out.append([pid, num(r.get('NR')), (names.get(pid) or {}).get('fullName', ''), r.get('POS') or '', toi, num(r.get('G')),
                    num(r.get('A')), num(r.get('SOG')), num(r.get('FOW')), num(r.get('FOL')), num(r.get('Hits')), num(r.get('PIM'))])
    return out if sum(x[4] for x in out) >= 0.8 * 5 * 1200 * done else None


def match_data(B, stats, up, raw, done):
    """Kvällens match i samma format som stats.json: events, pens, pps och names."""
    side = 'h' if up['home'] else 'a'
    ev = B.compact_pbp(raw)
    g = {'uuid': up['uuid'], 'data': {'ev': ev}}
    att = B.build_attempts(g)
    coef, ps_xg = stats['model']['coef'], stats['model']['ps_xg']
    names, idx = [], {}

    def nidx(pid, name):
        if not pid or pid == '?':
            return -1
        if pid not in idx:
            idx[pid] = len(names)
            names.append(name)
        return idx[pid]
    events, score = [], [0, 0]
    for a in att:
        if a['p'] > done or a['p'] > 3:
            continue
        a['xg'] = ps_xg if a['ps'] else B.predict(coef, a) if B.model_shot(a) else 0.0
        events.append(B.event_row(0, a, side, nidx))
        if a['goal']:
            score[0 if a['side'] == side else 1] += 1
    limit = done * 1200
    pens = [r[1:] for r in B.pen_rows(0, ev, side, nidx) if r[1] <= limit]
    pps = [[T, 1 if sd == side else 0] for T, sd in g.get('pp_starts', []) if T < limit]
    return {'events': [r[1:] for r in events], 'pens': pens, 'pps': pps, 'names': names, 'score': score}


# ---------------------------------------------------------------- inlägget

def link_line():
    return f'**[Följ matchen på live-sidan: skottkartan, perioderna och alla siffror →]({LIVE_URL})**'


def pre_text(up):
    opp, k = up['opp'], kickoff(up)
    head = f'HV71–{opp}' if up['home'] else f'{opp}–HV71'
    today = 'i kväll' if k.astimezone(P.TZ).hour >= 17 else 'i dag'
    where = 'hemma' if up['home'] else 'borta'
    L = [f'HV71 möter {opp} {where} {today}, nedsläpp kl. {hhmm(k)}. '
         'Statistiken laddas efter varje period, och en hel sammanfattning kommer när matchen är slut.', '',
         link_line(), '',
         f'Före matchen vinner HV71 i {P.pct(up["p_win"])} av fallen. '
         f'Hela genomgången av motståndet finns på [inför-sidan]({P.SITE}infor/).']
    return f'LIVE: {head}, nedsläpp {hhmm(k)}', '\n'.join(L).replace(' %', NB + '%')


def lead_text(up, score, xg, done, pnow):
    opp = up['opp']
    hv_g, opp_g = score
    when = f'Efter {ORD[done - 1]} perioden'
    if hv_g > opp_g:
        s = f'{when} leder HV71 med {hv_g}–{opp_g}.'
    elif hv_g < opp_g:
        s = f'{when} ligger HV71 under med {hv_g}–{opp_g}.'
    else:
        s = f'{when} står det {hv_g}–{opp_g}.'
    sh = xg[0] / (xg[0] + xg[1]) if xg[0] + xg[1] > 0 else 0.5
    s += (f' HV71 har haft mer av chanserna ({P.pct(sh)}).' if sh >= GR['live'] else
          f' {opp} har haft mer av chanserna ({P.pct(1 - sh)}).' if sh <= round(1 - GR['live'], 6) else ' Chanserna har varit jämna.')
    if pnow is not None:
        s += f' Vinstchansen just nu: {P.pct(pnow)} (före matchen {P.pct(up["p_win"])}).'
    return s


def period_text(up, m, done, pnow):
    xg = [sum(r[2] for r in m['events'] if r[1] == 1), sum(r[2] for r in m['events'] if r[1] == 0)]
    L = [lead_text(up, m['score'], xg, done, pnow), '', link_line(), '',
         '*Nästa uppdatering kommer efter nästa period. Siffrorna är framräknade ur SHL:s matchdata.*']
    hv_g, opp_g = m['score']
    hs, as_ = (hv_g, opp_g) if up['home'] else (opp_g, hv_g)
    title = f'LIVE: {P.match_title(up["home"], up["opp"], hs, as_)} efter {ORD[done - 1]} perioden'
    return title, '\n'.join(L).replace(' %', NB + '%')


def save_post(root, up, title, text, stage, log):
    posts_path = os.path.join(root, 'data', 'posts.json')
    pid = 'hv71-match-' + up['uuid']
    existing = next((x for x in P.load(posts_path) if x.get('id') == pid), None)
    if existing and (P.hand_edited(existing) or (existing.get('auto') or {}).get('stage') == 'final'):
        log('LIVE: inlägget rörs inte (handredigerat eller redan klart)')
        return pid
    if existing and existing.get('title') == title and existing.get('text') == text:
        return pid
    date = kickoff(up).astimezone(P.TZ).date().isoformat()
    P.save(posts_path, {'id': pid, 'kind': 'inlagg', 'tags': ['HV71'], 'title': title, 'date': date, 'text': text,
                        'auto': {'game': up['uuid'], 'stage': stage, 'hash': P.digest(text)}})
    log(f'LIVE: skrev "{title}"')
    return pid


def base_state(up, pid):
    return {'game': up['uuid'], 'home': up['home'], 'opp': up['opp'], 'iso': up['iso'], 'post_id': pid,
            'pre_p_win': up['p_win'], 'updated': dt.datetime.now(dt.timezone.utc).isoformat(timespec='minutes')}


def write_pre(stats, up, root, log, live_path):
    title, text = pre_text(up)
    pid = save_post(root, up, title, text, 'pre', log)
    write_json(live_path, {**base_state(up, pid), 'status': 'pre'})


def write_period(B, stats, up, raw, done, root, log, live_path):
    m = match_data(B, stats, up, raw, done)
    pnow = win_prob(stats, up, m['score'][0], m['score'][1], max(0, 3600 - done * 1200))
    side, ps, fo, pl = 'h' if up['home'] else 'a', None, None, None
    try:
        ps = B.get(f'/gameday/player-stats/{up["uuid"]}')
        fo = faceoffs(ps, side)
    except Exception:  # noqa: BLE001
        fo = None
    try:
        pl = player_rows(ps, side, done)
        B.log('LIVE: istid', 'finns' if pl else 'saknas hos SHL än')
    except Exception as e:  # noqa: BLE001
        B.log('LIVE: istiden kunde inte läsas:', type(e).__name__, e)
    title, text = period_text(up, m, done, pnow)
    pid = save_post(root, up, title, text, f'p{done}', log)
    live = {**base_state(up, pid), 'status': 'live', 'periods_done': done,
            'p_win_now': None if pnow is None else round(pnow, 3), 'fo': fo, 'pl': pl, **m}
    write_json(live_path, live)
    return live


def corsi_later(B, root, state, now):
    """Efter slutsignal: hämta en gång till (var tionde minut i högst CORSI_MIN minuter) tills SHL:s skottförsök
    per spelare för matchen har kommit. Uteblir de tas de av morgonkörningen. True = det här anropet är klart."""
    try:
        slut = dt.datetime.fromisoformat(state['updated'])
    except (KeyError, ValueError, TypeError):
        return False
    if state.get('status') != 'final' or not dt.timedelta(0) <= now - slut <= dt.timedelta(minutes=CORSI_MIN):
        return False
    pl = load_json(os.path.join(root, 'data', 'hv71', 'players.json')) or {}
    if state.get('game') in (pl.get('gcx') or {}):
        B.log('LIVE: matchen är klar, skottförsök per spelare finns')
        return True
    B.log('LIVE: matchen är klar, hämtar skottförsök per spelare')
    B.main()
    return True


def run(B):
    root = B.ROOT
    B.CORSI_KOLL = True          # se players.match_corsi
    stats = load_json(os.path.join(root, B.CONFIG['out_file']))
    if not stats:
        B.log('LIVE: ingen statistik än')
        return
    live_path = os.path.join(root, 'data', 'hv71', 'live.json')
    state = load_json(live_path) or {}
    now = dt.datetime.now(dt.timezone.utc)
    if corsi_later(B, root, state, now):
        return
    cands = [u for u in stats['hv'].get('upcoming', [])
             if kickoff(u) - dt.timedelta(hours=3) <= now <= kickoff(u) + dt.timedelta(hours=4, minutes=30)]
    if not cands:
        B.log('LIVE: ingen HV71-match i kväll just nu')
        return
    up = cands[0]
    same = state.get('game') == up['uuid']
    if same and state.get('status') == 'final':
        B.log('LIVE: matchen är redan klar')
        return

    series, regular, seasons = B.seasons_info()
    sched = B.schedule(seasons[0]['uuid'], series, regular)
    g = next((x for x in sched if x['uuid'] == up['uuid']), None)
    if not g:
        B.log('LIVE: matchen finns inte i SHL:s schema')
        return
    B.log(f"LIVE: SHL:s schema säger state={g['state']!r}")
    # Schemat från SHL kan stå kvar på 'pre-game' långt efter nedsläpp, så efter
    # nedsläpp avgör händelserna i play-by-play i stället.
    if g['state'] == 'pre-game' and now < kickoff(up):
        if not same or state.get('status') != 'pre':
            write_pre(stats, up, root, B.log, live_path)
        B.log('LIVE: före nedsläpp')
        return

    if g['state'] == 'post-game':
        B.log('LIVE: matchen är slut, kör hela statistiken')
        B.main()
        hv_s, op_s = (g['hs'], g['as']) if up['home'] else (g['as'], g['hs'])
        new = load_json(os.path.join(root, B.CONFIG['out_file'])) or {}
        done_g = next((x for x in (new.get('hv') or {}).get('games', []) if x['uuid'] == up['uuid']), None)
        if done_g:                       # resultatet ur statistiken (SHL:s schema kan hänga efter)
            hv_s, op_s = done_g['gf'], done_g['ga']
        keep = {k: v for k, v in state.items() if k not in ('status', 'updated', 'p_win_now')} if same else {}
        write_json(live_path, {**keep, **base_state(up, 'hv71-match-' + up['uuid']),
                               'status': 'final', 'score': [hv_s, op_s]})
        return

    raw = B.get(f'/gameday/play-by-play/{up["uuid"]}') or []
    done = 0
    for e in raw:
        if e.get('type') == 'period' and e.get('finished'):
            done = max(done, B.period(e.get('period')))
    done = min(done, 3)                   # övertid och straffar: vänta på slutresultatet
    if done == 0:
        if not same or state.get('status') != 'pre':
            write_pre(stats, up, root, B.log, live_path)
        B.log('LIVE: första perioden pågår')
        return
    if same and state.get('status') == 'live' and state.get('periods_done', 0) >= done:
        B.log(f'LIVE: inget nytt (period {done} redan skriven)')
        return
    write_period(B, stats, up, raw, done, root, B.log, live_path)
