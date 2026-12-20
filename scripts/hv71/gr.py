"""Gränserna för värderande text. Enda källan är hv71/granser.js (samma fil som sidorna läser)."""
import json
import math
import re
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2] / 'hv71' / 'granser.js'


def _load():
    lines = [ln for ln in _SRC.read_text(encoding='utf-8').splitlines() if not ln.lstrip().startswith('//')]
    txt = '\n'.join(lines)
    body = txt[txt.index('{'):txt.rindex('}') + 1]
    return json.loads(body)


GR = _load()


def outside(diff, xg):
    """Är skillnaden mellan mål och förväntade mål större än slumpen brukar ge? Samma regel överallt."""
    return abs(diff) >= max(GR['mal_min'], math.sqrt(max(xg, 0)))


def fav_level(p):
    """2 = HV71 klar favorit, 1 = favorit, 0 = jämnt, -1 = motståndaren favorit, -2 = HV71 klar underdog."""
    if p >= GR['klar']:
        return 2
    if p >= GR['favorit']:
        return 1
    if p <= round(1 - GR['klar'], 6):
        return -2
    if p <= round(1 - GR['favorit'], 6):
        return -1
    return 0
