"""Gemensamt för de automatiska inläggen: läsa, kolla handredigering och spara data/posts.json."""
import datetime as dt
import hashlib
import json
import os

try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo('Europe/Stockholm')
except Exception:  # noqa: BLE001
    TZ = dt.timezone(dt.timedelta(hours=1))

MONTHS = ['januari', 'februari', 'mars', 'april', 'maj', 'juni', 'juli', 'augusti',
          'september', 'oktober', 'november', 'december']
SITE = 'https://henrikb.se/hv71/'


def digest(text):
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]


def sv(v, d=1):
    if v is None:
        return '–'
    return f'{v:.{d}f}'.replace('.', ',').replace('-', '−')


def sg(v, d=1):
    return '–' if v is None else ('+' if v > 0 else '') + sv(v, d)


def pct(p):
    return f'{round(100 * p)} %'


def day(date):
    y, m, d = date[:10].split('-')
    return f'{int(d)} {MONTHS[int(m) - 1]}'


def load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def hand_edited(post):
    """Sant om någon ändrat inlägget i adminsidan. Då rör skripten det aldrig mer."""
    auto = post.get('auto') or {}
    return auto.get('hash') != digest(post.get('text', ''))


def save(path, post):
    posts = [post] + [x for x in load(path) if x.get('id') != post['id']]   # nyast först vid samma datum
    posts.sort(key=lambda x: x.get('date', ''), reverse=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(json.dumps(posts, ensure_ascii=False, indent=2) + '\n')
    os.replace(tmp, path)


def match_title(home, opp, hs, as_):
    return (f'HV71–{opp} {hs}–{as_}' if home else f'{opp}–HV71 {hs}–{as_}')
