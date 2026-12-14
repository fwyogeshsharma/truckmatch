"""Route history lookup.

Loads truck data from CSV files in data/incoming/ and provides a lookup for
trucks that have previously operated on a given route.  Used to suggest contacts
when no live trucks are available for a load.
"""
from __future__ import annotations

import csv
import logging
import re
from pathlib import Path

from .geo import normalise_city, CITIES, ALIASES

log = logging.getLogger("truckmatch.route_history")

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Each entry: {phone, name, truck_no, capacity, pickup, destinations, date, verified}
_cache: list[dict] | None = None


def _parse_phone(raw: str) -> str:
    """Extract the first 10-digit Indian mobile number from a (possibly multi-line) string."""
    m = re.search(r"(?:91)?([6-9]\d{9})", re.sub(r"\s+", "", raw))
    return m.group(1) if m else ""


def _local_normalise(name: str) -> str:
    """Normalise a city name using ONLY the local table (no Nominatim calls).

    This avoids rate-limiting when scanning thousands of rows.
    """
    if not name:
        return ""
    s = re.sub(r"\(.*?\)", "", str(name)).strip().lower()
    s = re.sub(r"[^a-z ]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if s in CITIES:
        return s
    if s in ALIASES:
        return ALIASES[s]
    for word in s.split():
        if word in CITIES:
            return word
        if word in ALIASES:
            return ALIASES[word]
    return s


def _load() -> list[dict]:
    global _cache
    if _cache is not None:
        return _cache

    _cache = []
    for csv_path in sorted(DATA_DIR.glob("incoming/*trucks*.csv")):
        try:
            with open(csv_path, encoding="utf-8", errors="ignore") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    phone = _parse_phone(row.get("Driver Phone", "") or row.get("Owner Phone", ""))
                    if not phone:
                        phone = _parse_phone(row.get("Owner Phone", ""))
                    if not phone:
                        continue
                    pickup = (row.get("Pickup (Head Office)", "") or "").strip()
                    dest_raw = (row.get("Destination", "") or "").strip()
                    destinations = [d.strip() for d in re.split(r"[,/]", dest_raw) if d.strip()]
                    _cache.append({
                        "phone": phone,
                        "name": (row.get("Driver Name", "") or row.get("Owner Name", "") or "").strip(),
                        "truck_no": (row.get("Truck Number", "") or "").strip(),
                        "capacity": (row.get("Capacity of Trucks", "") or "").strip(),
                        "pickup": pickup,
                        "pickup_norm": _local_normalise(pickup),
                        "destinations": destinations,
                        "dest_norms": [_local_normalise(d) for d in destinations],
                        "date": (row.get("Date", "") or "").strip(),
                        "verified": (row.get("Called and Verified", "") or "").strip().lower() == "yes",
                    })
            log.info("Loaded %d truck history entries from %s", len(_cache), csv_path.name)
        except Exception as e:
            log.warning("Failed to load %s: %s", csv_path, e)

    return _cache


def find_trucks_for_route(origin: str, destination: str, limit: int = 10) -> list[dict]:
    """Find trucks that have previously operated on a matching route.

    Returns up to *limit* entries, prioritising:
    1. Verified trucks
    2. Trucks with matching pickup AND destination
    3. Trucks with matching pickup only
    """
    entries = _load()
    if not entries:
        return []

    # Normalise the query using the full normaliser (may call Nominatim once for query terms)
    norm_origin = normalise_city(origin)
    norm_dest = normalise_city(destination)

    scored: list[tuple[int, dict]] = []
    seen_phones: set[str] = set()

    for e in entries:
        if not e["phone"] or e["phone"] in seen_phones:
            continue

        # Use pre-computed local normalisations (no API calls)
        pickup_match = e["pickup_norm"] == norm_origin if e["pickup_norm"] else False
        dest_match = norm_dest in e["dest_norms"] if e["dest_norms"] else False

        if not (pickup_match or dest_match):
            continue

        score = 0
        if pickup_match and dest_match:
            score = 3
        elif pickup_match:
            score = 2
        elif dest_match:
            score = 1
        if e["verified"]:
            score += 1

        scored.append((score, e))
        seen_phones.add(e["phone"])

    scored.sort(key=lambda x: x[0], reverse=True)
    return [entry for _, entry in scored[:limit]]


def format_truck_list(trucks: list[dict]) -> str:
    """Format a list of historical trucks as a readable text block."""
    if not trucks:
        return ""
    lines = []
    for i, t in enumerate(trucks, 1):
        parts = []
        if t["truck_no"]:
            parts.append(t["truck_no"])
        if t["name"]:
            parts.append(t["name"])
        parts.append(f"Ph: {t['phone']}")
        if t["capacity"]:
            parts.append(f"Cap: {t['capacity']}")
        route_parts = []
        if t["pickup"]:
            route_parts.append(t["pickup"])
        if t["destinations"]:
            route_parts.append(" / ".join(t["destinations"]))
        if route_parts:
            parts.append("Route: " + " -> ".join(route_parts))
        if t["verified"]:
            parts.append("(Verified)")
        lines.append(f"{i}. {' | '.join(parts)}")
    return "\n".join(lines)
