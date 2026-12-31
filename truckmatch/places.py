"""Indian towns by name: finds them in what an owner says (Hindi or roman), and gives their latitude and longitude.

The table is data/cities_in.csv: key, Hindi name, other spellings (old names, ASR spellings), city or state, lat, lon.
A town not in the table can still be placed: lookup() asks OpenStreetMap once (trip.city_latlon) and keeps the answer in
data/geo_cache.json, so the map service is asked once per name, not on every restart.
"""
from __future__ import annotations

import csv
import json
import math
import re
import threading
import unicodedata
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "data"
TABLE = DATA / "cities_in.csv"
CACHE = DATA / "geo_cache.json"
ROAD_FACTOR = 1.25                        # straight-line km -> road km (as in geo.py)

_lock = threading.Lock()
_places: dict[str, dict] = {}             # key -> {"key", "hi", "kind", "state", "lat", "lon"}
_names: dict[str, str] = {}               # every spelling, folded -> key
_longest = 1                              # the most words in one name


def fold(text: str) -> str:
    """One spelling for matching: lower case, no nukta, chandrabindu as anusvara, no punctuation, single spaces."""
    t = unicodedata.normalize("NFC", str(text or "")).lower()
    t = unicodedata.normalize("NFD", t).replace("\u093c", "")          # ड़ -> ड, ज़ -> ज
    t = unicodedata.normalize("NFC", t).replace("\u0901", "\u0902")     # ँ -> ं
    t = "".join(" " if unicodedata.category(c)[0] in "PSZC" else c for c in t)    # keeps Hindi vowel signs (Mn / Mc)
    return re.sub(r"\s+", " ", t).strip()


def _load() -> None:
    global _longest
    if _places:
        return
    with _lock:
        if _places:
            return
        with open(TABLE, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                p = {"key": r["key"], "hi": r["hi"], "kind": r["kind"], "state": r["state"],
                     "lat": float(r["lat"]) if r["lat"] else None, "lon": float(r["lon"]) if r["lon"] else None}
                _places[r["key"]] = p
                for name in [r["key"], r["hi"], *[a for a in r["aliases"].split("|") if a]]:
                    n = fold(name)
                    if n:
                        _names.setdefault(n, r["key"])
                        _longest = max(_longest, len(n.split()))


def place(key: str) -> dict | None:
    _load()
    return _places.get(key)


def key_of(name: str) -> str | None:
    """The table key for a name ("Bombay", "बम्बई" -> "mumbai"); None if it is not in the table."""
    _load()
    return _names.get(fold(name))


def find(text: str) -> list[dict]:
    """Every town or state named in the text, in order: [{"key", "kind", "start", "end"}] (start / end count words of
    fold(text)). The longest name wins ("कानपुर देहात" before "कानपुर")."""
    _load()
    words = fold(text).split()
    out, i = [], 0
    while i < len(words):
        for n in range(min(_longest, len(words) - i), 0, -1):
            key = _names.get(" ".join(words[i:i + n]))
            if key:
                out.append({"key": key, "kind": _places[key]["kind"], "start": i, "end": i + n})
                i += n
                break
        else:
            i += 1
    return out


def name_hi(key: str) -> str:
    p = place(key)
    return p["hi"] if p else key


def name_en(key: str) -> str:
    return " ".join(w.capitalize() for w in (key or "").split())


# ------------------------------------------------------------------ latitude and longitude
def _cache() -> dict:
    try:
        return json.loads(CACHE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def lookup(name: str, online: bool = True) -> tuple[float, float] | None:
    """(lat, lon) of a town: the table, then the kept map answers, then (online) OpenStreetMap once, kept for next time.
    None for a state or an unknown name."""
    key = key_of(name)
    if key:
        p = _places[key]
        return (p["lat"], p["lon"]) if p["lat"] is not None else None
    n = fold(name)
    if not n:
        return None
    kept = _cache()
    if n in kept:
        return tuple(kept[n]) if kept[n] else None
    if not online:
        return None
    from . import trip                                   # the map service (Nominatim), only when the table has no answer
    got = trip.city_latlon(name)
    with _lock:
        kept = _cache()
        kept[n] = list(got) if got else None
        try:
            CACHE.write_text(json.dumps(kept, ensure_ascii=False, indent=0), encoding="utf-8")
        except OSError:
            pass
    return got


def road_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Road distance estimate: straight line x 1.25."""
    (la1, lo1), (la2, lo2) = a, b
    p1, p2 = math.radians(la1), math.radians(la2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h)) * ROAD_FACTOR
