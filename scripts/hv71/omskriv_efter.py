"""
Skriver om efter-inlägget för en redan spelad HV71-match, t.ex. efter en rättning i beräkningen.

    python3 scripts/hv71/omskriv_efter.py <matchens uuid>

Läser data/hv71/stats.json (den nya beräkningen) och den senaste versionen av stats.json i git
där matchen ännu inte fanns (för "Facit mot förhandssnacket" och "Vad matchen betydde").
Inlägg som redigerats för hand rörs inte. Körs från repots rot.
"""

import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import aftermatch as A  # noqa: E402
import postio as P  # noqa: E402

STATS = 'data/hv71/stats.json'
POSTS = 'data/posts.json'


def git(*args):
    return subprocess.run(['git', *args], capture_output=True, text=True, check=True).stdout


def old_stats(uuid):
    """Senaste stats.json i git där matchen ännu inte är med."""
    for sha in git('log', '-n', '200', '--format=%H', '--', STATS).split():
        try:
            d = json.loads(git('show', f'{sha}:{STATS}'))
        except (subprocess.CalledProcessError, ValueError):
            continue
        if not any(g.get('uuid') == uuid for g in d.get('hv', {}).get('games', [])):
            return d
    return None


def main():
    if len(sys.argv) != 2:
        sys.exit('Ange matchens uuid, t.ex.: python3 scripts/hv71/omskriv_efter.py ppvigsrjw8')
    uuid = sys.argv[1].strip()
    with open(STATS, encoding='utf-8') as f:
        out = json.load(f)
    gi = next((i for i, g in enumerate(out['hv']['games']) if g['uuid'] == uuid), None)
    if gi is None:
        sys.exit(f'Matchen {uuid} finns inte i {STATS}.')
    pid = 'hv71-match-' + uuid
    existing = next((x for x in P.load(POSTS) if x.get('id') == pid), None)
    if existing and P.hand_edited(existing):
        sys.exit('Inlägget har redigerats för hand – rörs inte.')
    old = old_stats(uuid)
    if old is None:
        print('Hittade ingen äldre stats.json i git – "Facit" och "Vad matchen betydde" blir utan.')
    title, text = A.build(out, old, gi)
    g = out['hv']['games'][gi]
    P.save(POSTS, {'id': pid, 'kind': 'inlagg', 'tags': ['HV71'], 'title': title, 'date': g['date'], 'text': text,
                   'auto': {'game': uuid, 'stage': 'final', 'hash': P.digest(text)}})
    print(f'Skrev om "{title}".')


if __name__ == '__main__':
    main()
