"""When and where trucks that were not free will be free: one row per call answer, never overwritten.

    record(phone, free, ...)    a call's answer (free_words.FreeTalk.result()) -> a row, with an expiry
    latest(phone, truck_no)     the newest row for that truck
    free_near(city, by)         trucks expected free within `radius_km` of a town by a date: the newest row per truck first,
                                then only the ones still valid, with a time window, near enough; ranked best first
    chat_lines(...)             the "trucks likely free soon near X" lines for the load provider's chat (list only: nobody
                                is phoned by this)

Kept in SQLite (data/availability.db) always, so it works with the database off; when PostgreSQL is on, each row is also
written to its truck_availability table (db.save_availability). Design and numbers: docs/truck-availability-research.md;
the windows, expiry and score weights are starting values to tune.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import threading
from datetime import date, datetime, time as dtime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import places

IST = ZoneInfo("Asia/Kolkata")
DB_PATH = Path(os.environ.get("TRUCKMATCH_AVAIL_DB") or Path(__file__).resolve().parent.parent / "data" / "availability.db")
RADIUS_KM = 100                  # "near X": road km from the load's pickup town (guess; trailers may need more)
MAX_AGE_DAYS = 10                # an answer older than this is not listed, whatever it said
NOT_LISTED = ("booked_elsewhere", "inactive", "unknown")

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS truck_availability (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    phone         TEXT NOT NULL,
    truck_no      TEXT NOT NULL DEFAULT '',
    name          TEXT NOT NULL DEFAULT '',
    truck_type    TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL,
    now_city      TEXT NOT NULL DEFAULT '',
    trip_from     TEXT NOT NULL DEFAULT '',
    trip_to       TEXT NOT NULL DEFAULT '',
    free_city     TEXT NOT NULL DEFAULT '',
    free_city_said INTEGER NOT NULL DEFAULT 0,
    free_lat      REAL, free_lon REAL,
    free_from     TEXT, free_likely TEXT, free_to TEXT,      -- ISO time, UTC
    when_say      TEXT NOT NULL DEFAULT '',
    confidence    REAL NOT NULL DEFAULT 0,
    conf_level    TEXT NOT NULL DEFAULT 'low',
    wants_return  TEXT NOT NULL DEFAULT 'unknown',
    return_to     TEXT NOT NULL DEFAULT '',
    callback_at   TEXT,
    owner_words   TEXT NOT NULL DEFAULT '',
    raw           TEXT NOT NULL DEFAULT '{}',
    call_id       TEXT NOT NULL DEFAULT '',
    load_id       TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT 'call',
    created_at    TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    actual_free_at TEXT, actual_city TEXT                    -- filled later, to check the guesses against what happened
);
CREATE INDEX IF NOT EXISTS ta_latest ON truck_availability (phone, truck_no, created_at DESC);
CREATE INDEX IF NOT EXISTS ta_expires ON truck_availability (expires_at);
"""


def _db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=10)
    c.row_factory = sqlite3.Row
    c.executescript(SCHEMA)
    return c


def _utc(x) -> datetime | None:
    if not x:
        return None
    d = datetime.fromisoformat(x) if isinstance(x, str) else x
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def _iso(d: datetime | None) -> str | None:
    return d.astimezone(timezone.utc).isoformat(timespec="seconds") if d else None


def expires_at(free: dict, created: datetime) -> datetime:
    """Listable until: the window's end + 48 h; free now: 36 h; repair / no driver with no date: 7 days; else 72 h."""
    to = _utc(free.get("free_to"))
    if to:
        return to + timedelta(hours=48)
    st = free.get("status")
    if st == "free_now":
        return created + timedelta(hours=36)
    if st in ("repair", "no_driver"):
        return created + timedelta(days=7)
    return created + timedelta(hours=72)


def record(phone: str, free: dict, truck_no: str = "", name: str = "", truck_type: str = "", call_id: str = "",
           load_id: str = "", source: str = "call", now: datetime | None = None) -> dict | None:
    """Keeps one answer (free_words.FreeTalk.result()). Returns the row, or None when there is nothing to keep."""
    if not phone or not free or not free.get("status"):
        return None
    created = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    city = free.get("free_city") or ""
    pos = places.lookup(city, online=False) if city else None
    row = {"phone": phone, "truck_no": truck_no or "", "name": name or "", "truck_type": truck_type or "",
           "status": free["status"], "now_city": free.get("now_city") or "", "trip_from": free.get("trip_from") or "",
           "trip_to": free.get("trip_to") or "", "free_city": city, "free_city_said": int(bool(free.get("free_city_said"))),
           "free_lat": pos[0] if pos else None, "free_lon": pos[1] if pos else None,
           "free_from": _iso(_utc(free.get("free_from"))), "free_likely": _iso(_utc(free.get("free_likely"))),
           "free_to": _iso(_utc(free.get("free_to"))), "when_say": free.get("when_say") or "",
           "confidence": float(free.get("confidence") or 0), "conf_level": free.get("conf_level") or "low",
           "wants_return": free.get("wants_return") or "unknown", "return_to": free.get("return_to") or "",
           "callback_at": _iso(_utc(free.get("callback_at"))), "owner_words": (free.get("owner_words") or "")[:1000],
           "raw": json.dumps(free, ensure_ascii=False, default=str), "call_id": call_id or "", "load_id": load_id or "",
           "source": source, "created_at": _iso(created), "expires_at": _iso(expires_at(free, created))}
    with _lock:
        c = _db()
        try:
            cur = c.execute(f"INSERT INTO truck_availability ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                            tuple(row.values()))
            c.commit()
            row["id"] = cur.lastrowid
        finally:
            c.close()
    try:
        from . import db                                   # the PostgreSQL copy (when the database is on)
        db.save_availability(row)
    except Exception:
        pass
    return row


def latest(phone: str, truck_no: str = "") -> dict | None:
    with _lock:
        c = _db()
        try:
            r = c.execute("SELECT * FROM truck_availability WHERE phone=? AND truck_no=? ORDER BY created_at DESC, id DESC "
                          "LIMIT 1", (phone, truck_no or "")).fetchone()
        finally:
            c.close()
    return dict(r) if r else None


def _decayed(conf: float, created: datetime, free_to: datetime | None, now: datetime) -> float:
    """Confidence fades: half-life 12 h for a window ending within a day of the call, 24 h within 3 days, 48 h within 10,
    else 72 h."""
    span = ((free_to - created).total_seconds() / 3600) if free_to else 72
    half = 12 if span <= 24 else 24 if span <= 72 else 48 if span <= 240 else 72
    age = max((now - created).total_seconds() / 3600, 0)
    return conf * 0.5 ** (age / half)


def free_near(city: str, by: date, radius_km: float = RADIUS_KM, truck_type: str = "", exclude: set | None = None,
              now: datetime | None = None, limit: int = 5) -> list[dict]:
    """Trucks expected free within radius_km of `city` by the end of `by` (IST), best first. The newest answer per truck
    is taken FIRST: a later "booked elsewhere" hides an older "free"."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    here = places.lookup(city, online=False)
    if not here:
        return []
    end = datetime.combine(by, dtime(23, 59, 59), tzinfo=IST).astimezone(timezone.utc)
    box = radius_km / places.ROAD_FACTOR / 111.0 + 0.05                    # degrees of latitude, a little wide
    lon_box = box / max(math.cos(math.radians(here[0])), 0.2)
    with _lock:
        c = _db()
        try:
            rows = c.execute("""
                SELECT * FROM (
                    SELECT *, ROW_NUMBER() OVER (PARTITION BY phone, truck_no ORDER BY created_at DESC, id DESC) AS n
                    FROM truck_availability WHERE created_at >= ?)
                WHERE n = 1 AND expires_at > ? AND free_from IS NOT NULL AND free_from <= ?
                  AND free_lat BETWEEN ? AND ? AND free_lon BETWEEN ? AND ?""",
                (_iso(now - timedelta(days=MAX_AGE_DAYS)), _iso(now), _iso(end),
                 here[0] - box, here[0] + box, here[1] - lon_box, here[1] + lon_box)).fetchall()
        finally:
            c.close()
    out = []
    for r in map(dict, rows):
        if r["status"] in NOT_LISTED or r["conf_level"] not in ("medium", "high"):   # a worked-out town is not listed
            continue
        if exclude and r["phone"] in exclude:
            continue
        if truck_type and r["truck_type"] and r["truck_type"] != truck_type:
            continue
        km = places.road_km(here, (r["free_lat"], r["free_lon"]))
        if km > radius_km:
            continue
        created, likely = _utc(r["created_at"]), _utc(r["free_likely"]) or _utc(r["free_from"])
        conf = _decayed(r["confidence"], created, _utc(r["free_to"]), now)
        if conf < 0.1:
            continue
        gap_days = abs((end - timedelta(hours=10) - likely).total_seconds()) / 86400 if likely else 3
        age_days = (now - created).total_seconds() / 86400
        score = (0.40 * (1 - min(km / radius_km, 1)) + 0.25 * conf + 0.20 * (1 - min(gap_days / 3, 1))
                 + 0.15 * (1 - min(age_days / MAX_AGE_DAYS, 1)))
        out.append({**r, "km": round(km), "conf_now": round(conf, 2), "score": round(score, 3)})
    out.sort(key=lambda r: -r["score"])
    return out[:limit]


def _ago(created: datetime, now: datetime) -> str:
    h = (now - created).total_seconds() / 3600
    return "just now" if h < 1 else f"{h:.0f} h ago" if h < 24 else f"{h / 24:.0f} day(s) ago"


def chat_lines(city: str, by: date, exclude: set | None = None, truck_type: str = "", now: datetime | None = None) -> str:
    """'Trucks likely free soon near Jaipur by 02 Jan' and one line each, or "" when there are none. A list only."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    found = free_near(city, by, exclude=exclude, truck_type=truck_type, now=now)
    if not found:
        return ""
    lines = [f"Trucks likely free soon near {places.name_en(places.key_of(city) or city)} by {by.strftime('%d %b')} "
             "(what owners told us on calls; not confirmed, call them first):"]
    for i, r in enumerate(found, 1):
        likely = _utc(r["free_likely"]) or _utc(r["free_from"])
        who = " · ".join(x for x in (r["truck_no"], r["name"]) if x)
        where = places.name_en(r["free_city"]) + (f" ({r['km']} km away)" if r["km"] >= 10 else "")
        ret = {"yes": ", wants a return load", "no": ", no return load wanted"}.get(r["wants_return"], "")
        lines.append(f"{i}. {who + ' · ' if who else ''}{r['phone']} · free in {where} around "
                     f"{likely.astimezone(IST).strftime('%d %b %I %p').replace(' 0', ' ')}{ret} · said "
                     f"{_ago(_utc(r['created_at']), now)}")
    return "\n".join(lines)


def describe(free: dict) -> str:
    """One line about a "not free" answer for the chat: 'free in Surat around 02 Jan, wants a return load'."""
    if not free:
        return ""
    st = {"on_trip": "on a trip", "loading": "loading now", "unloading_wait": "waiting to unload", "repair": "in repair",
          "no_driver": "no driver now", "booked_elsewhere": "booked by another party", "inactive": "truck sold / not running",
          "free_later": "free later"}.get(free.get("status", ""), "")
    trip = (f"{places.name_en(free['trip_from'])} → {places.name_en(free['trip_to'])}" if free.get("trip_from") and free.get("trip_to")
            else "")
    likely = _utc(free.get("free_likely"))
    when_ = likely.astimezone(IST).strftime("%d %b") if likely else ""
    city = places.name_en(free.get("free_city") or "")
    free_part = ("free" + (f" in {city}" if city else "") + (f" around {when_}" if when_ else "")) if (city or when_) else ""
    ret = {"yes": "wants a return load" + (f" to {places.name_en(free['return_to'])}" if free.get("return_to") else ""),
           "no": "no return load wanted"}.get(free.get("wants_return", ""), "")
    parts = [p for p in (st, trip, free_part, ret) if p]
    if free.get("beyond"):
        parts.append("free only after a month or more")
    if free.get("callback_at"):
        parts.append("asked to be called around " + _utc(free["callback_at"]).astimezone(IST).strftime("%d %b"))
    return ", ".join(parts)
