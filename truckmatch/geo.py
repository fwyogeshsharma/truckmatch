"""Locations and distances.

A built-in table of Indian freight hubs is the fast path (no network call).
For unknown cities, Nominatim (OpenStreetMap) geocoding is used as a fallback.
Resolved cities are cached in memory so the API is called at most once per name.
"""
from __future__ import annotations

import logging
import math
import re

log = logging.getLogger("truckmatch.geo")

# (lat, lon) of major freight hubs. Extend freely.
CITIES = {
    "mumbai": (19.076, 72.878), "pune": (18.520, 73.857), "nashik": (19.998, 73.790),
    "nagpur": (21.146, 79.088), "aurangabad": (19.876, 75.343),
    "ahmedabad": (23.023, 72.571), "surat": (21.170, 72.831), "vadodara": (22.307, 73.181),
    "rajkot": (22.303, 70.802), "vapi": (20.371, 72.905), "morbi": (22.817, 70.837),
    "delhi": (28.704, 77.102), "gurgaon": (28.459, 77.027), "noida": (28.535, 77.391),
    "faridabad": (28.408, 77.318), "ghaziabad": (28.669, 77.454),
    "jaipur": (26.912, 75.787), "ludhiana": (30.901, 75.857), "kanpur": (26.449, 80.331),
    "lucknow": (26.847, 80.947), "indore": (22.720, 75.858), "bhopal": (23.260, 77.413),
    "kolkata": (22.573, 88.364), "jamshedpur": (22.805, 86.203), "raipur": (21.251, 81.630),
    "bhubaneswar": (20.296, 85.825), "patna": (25.594, 85.138), "guwahati": (26.144, 91.736),
    "chennai": (13.083, 80.271), "bengaluru": (12.972, 77.595), "hyderabad": (17.385, 78.487),
    "coimbatore": (11.017, 76.956), "hosur": (12.740, 77.825), "visakhapatnam": (17.687, 83.218),
    "kochi": (9.931, 76.267), "madurai": (9.925, 78.120), "vijayawada": (16.506, 80.648),
    "goa": (15.300, 74.124), "belgaum": (15.850, 74.498), "tirupur": (11.108, 77.341),
}

ALIASES = {
    "bombay": "mumbai", "navi mumbai": "mumbai", "bhiwandi": "mumbai", "thane": "mumbai",
    "jnpt": "mumbai", "nhava sheva": "mumbai", "chakan": "pune", "pimpri": "pune",
    "new delhi": "delhi", "ncr": "delhi", "gurugram": "gurgaon", "manesar": "gurgaon",
    "bangalore": "bengaluru", "blr": "bengaluru", "madras": "chennai", "sriperumbudur": "chennai",
    "calcutta": "kolkata", "howrah": "kolkata", "vizag": "visakhapatnam", "baroda": "vadodara",
    "amdavad": "ahmedabad", "sanand": "ahmedabad", "hyd": "hyderabad", "secunderabad": "hyderabad",
    "cochin": "kochi", "belagavi": "belgaum", "tiruppur": "tirupur", "mundra": "ahmedabad",
    "sandila": "lucknow", "hardoi": "lucknow", "unnao": "lucknow", "barabanki": "lucknow",
}

ROAD_FACTOR = 1.25  # straight-line km -> typical road km in India

# ------------------------------------------------------------------ Nominatim fallback

_geocoder = None                    # lazy-initialised Nominatim instance
_negative_cache: set[str] = set()   # names that Nominatim couldn't resolve


def _get_geocoder():
    global _geocoder
    if _geocoder is None:
        from geopy.geocoders import Nominatim
        _geocoder = Nominatim(user_agent="truckmatch", timeout=5)
    return _geocoder


def _geocode(name: str) -> str | None:
    """Try to resolve *name* via Nominatim.  Returns the city key if found, else None.

    On success the result is cached in CITIES so future lookups are instant.
    On failure the name is added to the negative cache.
    """
    if name in _negative_cache or len(name) < 3:
        return None
    try:
        geo = _get_geocoder()
        location = geo.geocode(f"{name}, India", country_codes="in", exactly_one=True)
        if location and location.latitude and location.longitude:
            CITIES[name] = (location.latitude, location.longitude)
            log.info("Geocoded '%s' -> (%.3f, %.3f)", name, location.latitude, location.longitude)
            return name
    except Exception as e:
        log.warning("Nominatim lookup failed for '%s': %s", name, e)
    _negative_cache.add(name)
    return None


# ------------------------------------------------------------------ public API

def normalise_city(name: str) -> str:
    """Map messy city text ('Bhiwandi (MH)', 'BLR') to a canonical key."""
    if not name:
        return ""
    s = re.sub(r"\(.*?\)", "", str(name)).strip().lower()
    s = re.sub(r"[^a-z ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    # Fast path: local table lookup
    if s in CITIES:
        return s
    if s in ALIASES:
        return ALIASES[s]
    for word in s.split():
        if word in CITIES:
            return word
        if word in ALIASES:
            return ALIASES[word]
    # Slow path: Nominatim geocoding fallback
    result = _geocode(s)
    if result:
        return result
    for word in s.split():
        result = _geocode(word)
        if result:
            return result
    return s  # unknown city: kept as-is, flagged later


def known(city: str) -> bool:
    return normalise_city(city) in CITIES


def _haversine(a, b) -> float:
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def road_km(a: str, b: str) -> float | None:
    """Estimated road distance in km, or None if a city is unknown."""
    ka, kb = normalise_city(a), normalise_city(b)
    if ka not in CITIES or kb not in CITIES:
        return None
    if ka == kb:
        return 15.0  # intra-city movement
    return round(_haversine(CITIES[ka], CITIES[kb]) * ROAD_FACTOR, 1)
