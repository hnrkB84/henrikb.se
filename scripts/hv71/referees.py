#!/usr/bin/env python3
"""
Håve-data – domarsidan. Skriver data/hv71/domare.json ur hockeydata-databasen (18 dec 2026).

Domarna kommer från Swehockey (tabellen sw_match, hämtas av /opt/hockeydata/domare.py),
utvisningarna från SHL:s egna matchhändelser (tabellen handelse, typ 'penalty').
Kopplingen match för match görs i vyn sw_shl (datum + lag).

Körs i morgonkörningen hemma (build.py anropar run() om databasen finns).
I GitHub Actions finns ingen databas – då görs inget och den gamla filen ligger kvar.

Fil (kompakt, siffror som index i listorna):
  refs, lines, players, teams {kod: namn}, off {kod: svenskt namn}
  games: [datum, tid, hemma, borta, [domare], [linjedomare], publik, mål hemma, mål borta, SHL-uuid, säsong (startår), typ r/p/q]
  seasons: [startår, ...] nyast först. Alla säsonger med SHL-utvisningar (från 2023/24) tas med.
  pens:  [match, sida 0=hemma 1=borta, spelare (index eller -1 = lagstraff), kod, minuter, period, sekund i perioden]
"""
import datetime
import json
import os

OFF = {   # utvisningarnas riktiga (engelska) namn – Henrik 18 dec 2026: inga svenska översättningar
    'TRIP': 'Tripping', 'ROUGH': 'Roughing', 'HOLD': 'Holding', 'HOOK': 'Hooking',
    'INTRF': 'Interference', 'SLASH': 'Slashing', 'HI-ST': 'High-sticking', 'CROSS': 'Cross-checking',
    'TOO-M': 'Too many men', 'DELAY': 'Delay of game', 'UN-SP': 'Unsportsmanlike conduct',
    'HO-ST': 'Holding the stick', 'ABUSE': 'Abuse of officials', 'BOARD': 'Boarding',
    'GK-INTRF': 'Goaltender interference', 'FIGHT': 'Fighting', 'DIV': 'Diving', 'KNEE': 'Kneeing',
    'IL-HEAD': 'Illegal check to the head', 'CHARG': 'Charging', 'ELBOW': 'Elbowing',
    'IL-EQ': 'Illegal equipment', 'SLEW': 'Slew-footing', 'IL-HANDL': 'Handling the puck',
    'CLOSE': 'Closing hand on puck', 'P-SHOT': 'Penalty shot',
    'CHE-B': 'Checking from behind',
    'L-BENCH': 'Leaving the bench',
    'H-BUT': 'Head-butting',
    'KICK': 'Kicking',
    'THR-E': 'Throwing equipment',
    'AWD-G': 'Awarded goal',
    'SPEAR': 'Spearing',
    'IL-ST': 'Illegal stick',
    'BUT-E': 'Butt-ending',
    'PH-ABUSE': 'Physical abuse of officials',
    'BR-ST': 'Broken stick',
}
MIN_KEYS = ('minorTime', 'doubleMinorTime', 'majorTime', 'misconductTime', 'gMTime', 'mPTime', 'benchTime')


def build(cur, sasonger):
    cur.execute("""SELECT s.sw_id, s.datum, s.tid, s.hemma_kod, s.borta_kod, s.domare, s.linjedomare, s.publik,
                          m.uuid, m.mal_hemma, m.mal_borta, lh.namn, lb.namn, s.sasong, m.speltyp
                   FROM sw_match s JOIN sw_shl x ON x.sw_id = s.sw_id JOIN match m ON m.uuid = x.match
                   JOIN lag lh ON lh.uuid = m.hemma JOIN lag lb ON lb.uuid = m.borta
                   WHERE s.sasong = ANY(%s) AND cardinality(s.domare) > 0 ORDER BY s.datum, s.tid, s.sw_id""", (sasonger,))
    rows = cur.fetchall()
    refs, lines, players, teams = [], [], [], {}
    ix = lambda lst, v: lst.index(v) if v in lst else (lst.append(v) or len(lst) - 1)
    games, gi = [], {}
    for sw, d, t, hk, bk, dom, lin, pub, uuid, gh, gb, hn, bn, sa, typ in rows:
        teams.setdefault(hk, hn); teams.setdefault(bk, bn)
        gi[uuid] = len(games)
        games.append([d.isoformat(), t or '', hk, bk, [ix(refs, r) for r in dom], [ix(lines, r) for r in (lin or [])],
                      pub, gh, gb, uuid, sa, {'playoff': 'p', 'qualdown': 'q'}.get(typ, 'r')])
    pens = []
    if gi:
        cur.execute("""SELECT h.match, h.sida, h.period, h.tid, h.radata FROM handelse h
                       WHERE h.typ = 'penalty' AND h.match = ANY(%s) ORDER BY h.match, h.period, h.tid, h.nr""", (list(gi),))
        for match, sida, per, tid, r in cur.fetchall():
            r = r or {}
            v = r.get('variant') or {}
            mins = 0
            for k in MIN_KEYS:
                try:
                    mins += int(v.get(k) or 0)
                except (TypeError, ValueError):
                    pass
            p = r.get('player') or {}
            namn = ' '.join(x for x in (p.get('firstName'), p.get('familyName')) if x).strip()
            pens.append([gi[match], 0 if sida == 'h' else 1, ix(players, namn) if namn else -1,
                         r.get('offence') or '?', mins, per, tid])
    return {
        'updated': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M+00:00'),
        'season': f'{max(sasonger)}/{max(sasonger) + 1}', 'seasons': sorted({g[10] for g in games}, reverse=True), 'source': 'Domare: Swehockey. Utvisningar: SHL:s matchhändelser.',
        'refs': refs, 'lines': lines, 'players': players, 'teams': teams,
        'off': {k: OFF.get(k, k) for k in sorted({p[3] for p in pens})},
        'games': games, 'pens': pens,
    }


def run(root, log=print):
    """Anropas av build.py. Gör inget om databasen inte finns (t.ex. i GitHub Actions)."""
    try:
        import psycopg2
    except ImportError:
        log('Domare: psycopg2 saknas, hoppar över')
        return False
    try:
        con = psycopg2.connect(dbname='hockey', connect_timeout=5)
    except Exception as e:  # noqa: BLE001
        log(f'Domare: ingen databas ({e.__class__.__name__}), hoppar över')
        return False
    try:
        cur = con.cursor()
        cur.execute("SELECT to_regclass('sw_match') IS NOT NULL AND to_regclass('sw_shl') IS NOT NULL")
        if not cur.fetchone()[0]:
            log('Domare: tabellerna sw_match/sw_shl saknas, hoppar över')
            return False
        # Alla säsonger där SHL:s utvisningar finns (handelse börjar 2023/24)
        cur.execute('SELECT array_agg(DISTINCT sasong) FROM sw_match WHERE sasong >= 2023')
        sasonger = cur.fetchone()[0]
        if not sasonger:
            log('Domare: inga matcher än')
            return False
        data = build(cur, sasonger)
    finally:
        con.close()
    if not data['games']:
        log('Domare: inga kopplade matcher, filen lämnas orörd')
        return False
    path = os.path.join(root, 'data', 'hv71', 'domare.json')
    try:
        with open(path, encoding='utf-8') as f:
            old = json.load(f)
        if {k: v for k, v in old.items() if k != 'updated'} == json.loads(json.dumps({k: v for k, v in data.items() if k != 'updated'})):
            log('Domare: oförändrat')
            return True
    except (OSError, ValueError):
        pass
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    log(f"Domare: {len(data['games'])} matcher ({len(data['seasons'])} säsonger), {len(data['refs'])} domare, {len(data['pens'])} utvisningar")
    return True


if __name__ == '__main__':
    run(os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..')))
