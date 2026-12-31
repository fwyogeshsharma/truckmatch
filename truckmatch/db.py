"""The local PostgreSQL database: loads, calls (with every line said), bookings and chat lines, kept for the next upgrades.

  loads        one row per load posted (route, weight, truck size, company, goods) and what it ended as
  calls        one row per call: the number, the stage (call / book), how it ended, the price and the price per ton
  call_turns   every line of every call, in order: what the truck owner said and what the agent said
  call_traces  the whole recorded conversation of a call (kept apart, so the calls table stays light)
  users, chats each login and its chats (title, load, the chat's saved state); the main copy, the chat files are a backup
  messages     every chat line (what the user said, what the agent said)
  bookings     (view) the booked loads: route, company, price, price per ton, the truck owner's number

The questions it answers: what did this truck owner say last time, at what price did we book this route, how much per ton
did it cost us last time (see route_history / owner_history / list_calls).

If the database is not reachable the app goes on without it: nothing here may stop a call or a chat.
Writes go on one background thread, in order, so a chat reply never waits for the database; a read first waits (at most
a few seconds) for the writes queued before it. A few open connections are kept and reused. Rupee amounts are whole rupees.
Run it with the Homebrew PostgreSQL 17 on port 5433 (the machine's own PostgreSQL 15 keeps 5432):
  brew services start postgresql@17        createdb -p 5433 -h /tmp truckmatch
"""
from __future__ import annotations

import atexit
import logging
import os
import queue
import threading
from datetime import datetime

log = logging.getLogger("truckmatch.db")

URL = os.environ.get("TRUCKMATCH_PG", "postgresql://localhost:5433/truckmatch")
ENABLED = os.environ.get("TRUCKMATCH_DB", "on").lower() not in ("off", "0", "no")

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:                                         # pip install "psycopg[binary]"
    psycopg = None

POOL_MAX = 4               # open connections kept for reuse
QUEUE_MAX = 5000           # writes waiting for the database; past this one is dropped (the chat files still have it)
READ_WAIT_SECS = 3.0       # a read first waits (at most this long) for the writes queued before it

_lock = threading.Lock()
_ready = False
_failed_at = 0.0
_pool: list = []                       # idle (url, connection), reused
_pool_lock = threading.Lock()
_known: set = set()                    # (phone, chat) whose user and chat rows exist: not made again on every line
_q: queue.Queue = queue.Queue(maxsize=QUEUE_MAX)
_cv = threading.Condition()
_queued = 0
_done = 0
_writer: threading.Thread | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS loads (
    load_id        TEXT PRIMARY KEY,
    company        TEXT NOT NULL DEFAULT '',
    phone          TEXT NOT NULL DEFAULT '',
    origin         TEXT NOT NULL,
    destination    TEXT NOT NULL,
    weight_tonnes  DOUBLE PRECISION NOT NULL,
    truck_type     TEXT NOT NULL DEFAULT '',
    truck_size     TEXT NOT NULL DEFAULT '',
    truck_wheels   TEXT NOT NULL DEFAULT '',
    truck_feet     TEXT NOT NULL DEFAULT '',
    material       TEXT NOT NULL DEFAULT '',
    pickup_date    DATE,
    budget_inr     BIGINT,
    state          TEXT NOT NULL DEFAULT 'posted',
    agreed_price_inr BIGINT,
    price_per_ton  DOUBLE PRECISION,
    booked_number  TEXT NOT NULL DEFAULT '',
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    booked_at      TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS loads_route ON loads (origin, destination);
CREATE INDEX IF NOT EXISTS loads_company ON loads (company);

CREATE TABLE IF NOT EXISTS calls (
    id             BIGSERIAL PRIMARY KEY,
    load_id        TEXT REFERENCES loads(load_id) ON DELETE SET NULL,
    number         TEXT NOT NULL,
    stage          TEXT NOT NULL DEFAULT 'call',
    company        TEXT NOT NULL DEFAULT '',
    requested_by   TEXT NOT NULL DEFAULT '',
    started_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_at       TIMESTAMPTZ,
    result         TEXT NOT NULL DEFAULT 'dialling',
    booked         BOOLEAN NOT NULL DEFAULT FALSE,
    price_inr      BIGINT,
    price_per_ton  DOUBLE PRECISION,
    big_truck      INTEGER NOT NULL DEFAULT 0,
    duration_secs  DOUBLE PRECISION,
    call_id        TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS calls_number ON calls (number, started_at DESC);
CREATE INDEX IF NOT EXISTS calls_load ON calls (load_id);

CREATE TABLE IF NOT EXISTS call_turns (
    id        BIGSERIAL PRIMARY KEY,
    call_row  BIGINT NOT NULL REFERENCES calls(id) ON DELETE CASCADE,
    n         INTEGER NOT NULL,
    who       TEXT NOT NULL,
    text      TEXT NOT NULL,
    at_secs   DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS call_turns_call ON call_turns (call_row, n);

ALTER TABLE calls ADD COLUMN IF NOT EXISTS agent TEXT NOT NULL DEFAULT 'tezzmax';        -- which call agent phoned him
ALTER TABLE calls ADD COLUMN IF NOT EXISTS owner_cap_inr BIGINT;      -- the most this call could pay (from his last deal)

-- the whole conversation as the voice laptop recorded it (every turn, what was understood, why the agent said each line):
-- kept apart from calls, so listing and counting calls stays light
CREATE TABLE IF NOT EXISTS call_traces (
    call_row  BIGINT PRIMARY KEY REFERENCES calls(id) ON DELETE CASCADE,
    trace     JSONB NOT NULL
);
DO $$
BEGIN
    -- an older database: the traces move out of calls (copied first, then the column goes)
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'calls' AND column_name = 'trace') THEN
        INSERT INTO call_traces (call_row, trace) SELECT id, trace FROM calls WHERE trace IS NOT NULL ON CONFLICT DO NOTHING;
        ALTER TABLE calls DROP COLUMN trace;
    END IF;
    -- an older database: rupee amounts become whole rupees (the bookings view is made again below)
    IF EXISTS (SELECT 1 FROM information_schema.columns
               WHERE table_schema = current_schema() AND table_name = 'calls' AND column_name = 'price_inr'
                 AND data_type = 'double precision') THEN
        DROP VIEW IF EXISTS bookings;
        ALTER TABLE loads ALTER COLUMN budget_inr TYPE BIGINT USING round(budget_inr),
                          ALTER COLUMN agreed_price_inr TYPE BIGINT USING round(agreed_price_inr);
        ALTER TABLE calls ALTER COLUMN price_inr TYPE BIGINT USING round(price_inr),
                          ALTER COLUMN owner_cap_inr TYPE BIGINT USING round(owner_cap_inr);
    END IF;
END $$;
ALTER TABLE call_turns ADD COLUMN IF NOT EXISTS why TEXT NOT NULL DEFAULT '';
ALTER TABLE call_turns ADD COLUMN IF NOT EXISTS meta JSONB;

CREATE TABLE IF NOT EXISTS messages (
    id     BIGSERIAL PRIMARY KEY,
    phone  TEXT NOT NULL,
    chat   TEXT NOT NULL,
    who    TEXT NOT NULL,
    text   TEXT NOT NULL,
    at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS messages_chat ON messages (phone, chat, at);

-- the chats of each login: the user (as in the app's login), each chat with its saved state, and every line
CREATE TABLE IF NOT EXISTS users (
    phone         TEXT PRIMARY KEY,          -- the login: the phone's digits, as the chat files name it
    name          TEXT NOT NULL DEFAULT '',
    role          TEXT NOT NULL DEFAULT '',
    company       TEXT NOT NULL DEFAULT '',
    registered_at TIMESTAMPTZ,
    last_seen_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS chats (
    phone       TEXT NOT NULL,
    chat        TEXT NOT NULL,
    title       TEXT NOT NULL DEFAULT 'New chat',
    company     TEXT NOT NULL DEFAULT '',
    load_id     TEXT,
    state       JSONB,                       -- the chat's saved state (draft, pending questions, loads), as in the chat file
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    deleted_at  TIMESTAMPTZ,                 -- deleted in the app: still kept here
    PRIMARY KEY (phone, chat)
);
ALTER TABLE messages ADD COLUMN IF NOT EXISTS archived_at TIMESTAMPTZ;        -- cleared in the app: still kept here
CREATE INDEX IF NOT EXISTS chats_user ON chats (phone, updated_at DESC);

-- the RR agent's check-in call for a confirmed booking: when to phone, what the driver said, where that is on the map
CREATE TABLE IF NOT EXISTS checkins (
    id          BIGSERIAL PRIMARY KEY,
    load_id     TEXT NOT NULL,
    number      TEXT NOT NULL,
    token       TEXT NOT NULL UNIQUE,            -- the map page's address: not guessable
    chat_key    TEXT NOT NULL DEFAULT '',        -- the chat that asked for the booking: gets the result
    due_at      TIMESTAMPTZ NOT NULL,
    status      TEXT NOT NULL DEFAULT 'scheduled',   -- scheduled | queued | done | no_location | failed
    load        JSONB,                           -- the load, as the call needs it
    trip        JSONB,                           -- the road from loading to unloading (points, km, hours)
    place_said  TEXT NOT NULL DEFAULT '',
    here        JSONB,                           -- the place found: latitude, longitude, km done and left
    remaining   JSONB,                           -- the road from there to the unloading point
    call_row    BIGINT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    done_at     TIMESTAMPTZ,
    UNIQUE (load_id, number)
);
CREATE INDEX IF NOT EXISTS checkins_due ON checkins (status, due_at);

-- when and where a truck that was not free will be free: one row per call answer, never changed (a copy of
-- data/availability.db, see truckmatch/availability.py)
CREATE TABLE IF NOT EXISTS truck_availability (
    id            BIGSERIAL PRIMARY KEY,
    phone         TEXT NOT NULL,
    truck_no      TEXT NOT NULL DEFAULT '',
    name          TEXT NOT NULL DEFAULT '',
    truck_type    TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL,
    now_city      TEXT NOT NULL DEFAULT '',
    trip_from     TEXT NOT NULL DEFAULT '',
    trip_to       TEXT NOT NULL DEFAULT '',
    free_city     TEXT NOT NULL DEFAULT '',
    free_city_said BOOLEAN NOT NULL DEFAULT false,
    free_lat      DOUBLE PRECISION, free_lon DOUBLE PRECISION,
    free_from     TIMESTAMPTZ, free_likely TIMESTAMPTZ, free_to TIMESTAMPTZ,
    when_say      TEXT NOT NULL DEFAULT '',
    confidence    REAL NOT NULL DEFAULT 0,
    conf_level    TEXT NOT NULL DEFAULT 'low',
    wants_return  TEXT NOT NULL DEFAULT 'unknown',
    return_to     TEXT NOT NULL DEFAULT '',
    callback_at   TIMESTAMPTZ,
    owner_words   TEXT NOT NULL DEFAULT '',
    raw           JSONB NOT NULL DEFAULT '{}',
    call_id       TEXT NOT NULL DEFAULT '',
    load_id       TEXT NOT NULL DEFAULT '',
    source        TEXT NOT NULL DEFAULT 'call',
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at    TIMESTAMPTZ NOT NULL,
    actual_free_at TIMESTAMPTZ, actual_city TEXT
);
CREATE INDEX IF NOT EXISTS ta_latest ON truck_availability (phone, truck_no, created_at DESC);
CREATE INDEX IF NOT EXISTS ta_expires ON truck_availability (expires_at);

CREATE OR REPLACE VIEW bookings AS
SELECT c.id AS call_row, c.ended_at AS booked_at, c.number AS truck_owner_number, c.stage, l.load_id, l.company,
       l.origin, l.destination, l.weight_tonnes, l.truck_size, l.truck_wheels, l.truck_feet, l.material,
       c.price_inr, c.price_per_ton
FROM calls c JOIN loads l USING (load_id)
WHERE c.booked AND c.price_inr IS NOT NULL;
"""


def _connect():
    return psycopg.connect(URL, autocommit=True, connect_timeout=2, row_factory=dict_row)


def _close(c) -> None:
    try:
        c.close()
    except Exception:
        pass


def _drop_pool() -> None:
    with _pool_lock:
        old = _pool[:]
        _pool.clear()
    for _, c in old:
        _close(c)


def _take():
    """An open connection: a kept one if there is one, else a new one."""
    with _pool_lock:
        while _pool:
            url, c = _pool.pop()
            if url == URL and not c.closed and not getattr(c, "broken", False):
                return url, c
            _close(c)
    return URL, _connect()


def _give(url: str, c) -> None:
    """Back to the kept ones (at most POOL_MAX), or closed."""
    with _pool_lock:
        if url == URL and not c.closed and not getattr(c, "broken", False) and len(_pool) < POOL_MAX:
            _pool.append((url, c))
            return
    _close(c)


def available() -> bool:
    """True if the database can be used now (created on first use). Tries again at most every 20 seconds."""
    global _ready, _failed_at
    if not ENABLED or psycopg is None:
        return False
    if _ready:
        return True
    import time
    if time.monotonic() - _failed_at < 20 and _failed_at:
        return False
    with _lock:
        if _ready:
            return True
        try:
            _drop_pool()                                    # e.g. the database was recreated: no old connections
            _known.clear()
            with _connect() as c:
                c.execute(SCHEMA)
            _ready = True
            log.info("database ready: %s", URL)
        except Exception as e:                              # not running / not created yet
            _failed_at = time.monotonic()
            log.warning("database not available (%s): the app goes on without it", str(e).splitlines()[0][:120])
    return _ready


def _use(fn, default=None):
    """fn(connection) on a kept connection. Never raises: default if the database fails. A kept connection that went
    stale (the database restarted) is replaced once."""
    global _ready, _failed_at
    if not available():
        return default
    for attempt in (1, 2):
        c = None
        try:
            url, c = _take()
            out = fn(c)
            _give(url, c)
            return out
        except psycopg.OperationalError:
            if c is not None:
                _close(c)
            if attempt == 1:
                continue
            import time
            _ready, _failed_at = False, time.monotonic()    # unreachable: wait before trying again
            log.warning("database unreachable: the app goes on without it")
        except Exception:
            if c is not None:
                _close(c)
            _ready = False                                  # e.g. a table was dropped: make the tables again next time
            log.exception("database statement failed")
        return default
    return default


def _run(sql: str, args: tuple | dict = (), fetch: str = ""):
    """Runs one statement now. fetch: "one" / "all" / "count" (rows changed) / "" (True when done). Waits first for the
    writes queued before it. Never raises: None (or []) if the database fails."""
    flush()
    def go(c):
        cur = c.execute(sql, args)
        if fetch == "all":
            return cur.fetchall()
        if fetch == "one":
            return cur.fetchone()
        if fetch == "count":
            return cur.rowcount
        return True
    return _use(go, [] if fetch == "all" else None)


def _many(sql: str, rows: list) -> None:
    """One statement for many rows, on one connection."""
    if rows:
        _use(lambda c: c.cursor().executemany(sql, rows))


# ------------------------------------------------------------------ the writer (writes in order, in the background)
def _mark_done() -> None:
    global _done
    with _cv:
        _done += 1
        _cv.notify_all()


def _write_loop() -> None:
    while True:
        job = _q.get()
        try:
            job() if callable(job) else _run(*job)
        except Exception:
            log.exception("database write failed")
        finally:
            _mark_done()


def _write(job) -> None:
    """A write, queued: the chat or the call goes on at once, the database catches up a moment later, in order.
    job: (sql, args) or a function."""
    global _queued, _writer
    if not ENABLED or psycopg is None:
        return
    with _cv:
        if _writer is None or not _writer.is_alive():
            _writer = threading.Thread(target=_write_loop, name="db-writer", daemon=True)
            _writer.start()
        _queued += 1
    try:
        _q.put_nowait(job)
    except queue.Full:
        log.warning("database writes falling behind: one dropped (the chat files still have it)")
        _mark_done()


def flush(timeout: float = READ_WAIT_SECS) -> bool:
    """Waits until the writes queued so far are in the database (at most timeout seconds). True: all written."""
    if not ENABLED or psycopg is None or threading.current_thread() is _writer:
        return True
    with _cv:
        target = _queued
        return _cv.wait_for(lambda: _done >= target, timeout)


atexit.register(flush, 5.0)


def _rupees(x):
    """A rupee amount as whole rupees (None stays None)."""
    try:
        return int(round(float(x))) if x is not None else None
    except (TypeError, ValueError):
        return None


def _num(x):
    try:
        return float(x) if x is not None else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ writing
def save_load(L, state: str = "posted") -> None:
    """A load, when it is posted or changed (the same load id is updated)."""
    _write(("""INSERT INTO loads (load_id, company, phone, origin, destination, weight_tonnes, truck_type, truck_size, truck_wheels,
                                truck_feet, material, pickup_date, budget_inr, state)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (load_id) DO UPDATE SET company=EXCLUDED.company, truck_type=EXCLUDED.truck_type,
              weight_tonnes=EXCLUDED.weight_tonnes, truck_size=EXCLUDED.truck_size, truck_wheels=EXCLUDED.truck_wheels,
              truck_feet=EXCLUDED.truck_feet, material=EXCLUDED.material, pickup_date=EXCLUDED.pickup_date,
              budget_inr=EXCLUDED.budget_inr""",
         (L.load_id, L.company or "", L.phone or "", L.origin, L.destination, L.weight_tonnes, L.truck_type or "",
          L.truck_size or "", getattr(L, "truck_wheels", "") or "", getattr(L, "truck_feet", "") or "", L.material or "",
          L.pickup_date, _rupees(getattr(L, "budget_inr", None)), state)))


def set_load_state(load_id: str, state: str) -> None:
    _write(("UPDATE loads SET state=%s WHERE load_id=%s", (state, load_id)))


def owner_price_cap(number: str, origin: str, destination: str, weight: float, days: int = 90) -> dict | None:
    """The most we pay this truck owner on this route: what he agreed to last time (the newest booked price deal of the last
    `days` days on the same route), as a price per ton times this load's weight. None: no such deal, no cap."""
    row = _run("""SELECT c.ended_at, c.price_inr, l.weight_tonnes, COALESCE(c.price_per_ton, c.price_inr / NULLIF(l.weight_tonnes, 0)) AS per_ton
                  FROM calls c JOIN loads l USING (load_id)
                  WHERE c.number=%s AND c.booked AND c.price_inr IS NOT NULL AND c.stage='call'
                    AND c.ended_at > now() - make_interval(days => %s)
                    AND lower(l.origin)=%s AND lower(l.destination)=%s
                  ORDER BY c.ended_at DESC LIMIT 1""", (number, days, _city(origin), _city(destination)), "one")
    if not row or not row["per_ton"] or not weight:
        return None
    return {"amount": round(row["per_ton"] * weight), "per_ton": round(row["per_ton"], 2), "last_price": row["price_inr"],
            "last_weight": row["weight_tonnes"], "agreed_on": row["ended_at"].date().isoformat(), "days": days}


def call_started(item: dict) -> int | None:
    """A call handed to the dialler. Returns the row id (kept with the call until its result comes)."""
    load = item.get("load") or {}
    _run("""UPDATE calls SET result='no result reported' WHERE result='dialling' AND started_at < now() - interval '30 minutes'""")
    row = _run("""INSERT INTO calls (load_id, number, stage, company, requested_by, owner_cap_inr, agent) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
               (load.get("load_id") if load else None, item.get("number", ""), item.get("stage", "call"),
                (load or {}).get("company", "") or "", item.get("requester", "") or "",
                _rupees((item.get("owner_cap") or {}).get("amount")), item.get("agent") or "tezzmax"), fetch="one")
    if row and load.get("load_id") and not _run("SELECT 1 FROM loads WHERE load_id=%s", (load["load_id"],), "one"):
        _run("UPDATE calls SET load_id=NULL WHERE id=%s", (row["id"],))          # a demo load that was never saved
    return row["id"] if row else None


def call_finished(db_id: int | None, number: str, result: str, booked: bool, price, big_truck: int = 0,
                  duration=None, call_id: str = "", turns: list | None = None, load: dict | None = None,
                  trace: dict | None = None) -> None:
    """How a call ended, every line said on it, and (a booking) the price and the price per ton on the load.
    trace: the whole conversation as the voice laptop recorded it. A report sent again (same call_id) fills the same row.
    Written in the background (what is sent is taken now)."""
    import json
    turns = [(t.get("who", ""), str(t["text"])[:4000], _num(t.get("t")), str(t.get("why") or "")[:500],
              json.dumps(t["meta"], ensure_ascii=False, default=str) if t.get("meta") else None)
             for t in (turns or []) if t.get("text")]
    trace = json.dumps(trace, ensure_ascii=False, default=str) if trace else None
    load = dict(load or {})
    _write(lambda: _call_finished(db_id, number, result, booked, price, big_truck, duration, call_id, turns, load, trace))


def _call_finished(db_id, number, result, booked, price, big_truck, duration, call_id, turns, load, trace) -> None:
    if db_id is None and call_id:
        row = _run("SELECT id FROM calls WHERE call_id=%s AND number=%s ORDER BY id DESC LIMIT 1", (call_id, number), "one")
        db_id = row["id"] if row else None
        if db_id:
            _run("DELETE FROM call_turns WHERE call_row=%s", (db_id,))
    if db_id is None:
        row = _run("INSERT INTO calls (number, load_id, stage, company) VALUES (%s,%s,'call',%s) RETURNING id",
                   (number, (load or {}).get("load_id") if _run("SELECT 1 FROM loads WHERE load_id=%s",
                                                                 ((load or {}).get("load_id"),), "one") else None,
                    (load or {}).get("company", "") or ""), "one")
        db_id = row["id"] if row else None
    if db_id is None:
        return
    weight = _num((load or {}).get("weight_tonnes"))
    price = _rupees(price)
    per_ton = round(price / weight, 2) if price and weight else None
    _run("""UPDATE calls SET ended_at=now(), result=%s, booked=%s, price_inr=%s, price_per_ton=%s, big_truck=%s,
            duration_secs=%s, call_id=%s WHERE id=%s""",
         (result, bool(booked), price, per_ton, int(big_truck or 0), _num(duration), call_id or "", db_id))
    if trace:
        _run("""INSERT INTO call_traces (call_row, trace) VALUES (%s,%s)
                ON CONFLICT (call_row) DO UPDATE SET trace=EXCLUDED.trace""", (db_id, trace))
    _many("INSERT INTO call_turns (call_row, n, who, text, at_secs, why, meta) VALUES (%s,%s,%s,%s,%s,%s,%s)",
          [(db_id, n, *t) for n, t in enumerate(turns, 1)])
    if booked and (load or {}).get("load_id"):
        _run("""UPDATE loads SET state='booked', agreed_price_inr=COALESCE(%s, agreed_price_inr),
                price_per_ton=COALESCE(%s, price_per_ton), booked_number=%s, booked_at=now() WHERE load_id=%s""",
             (price, per_ton, number, load["load_id"]))


# ------------------------------------------------------------------ trucks not free now: when and where they will be
_AVAIL_COLS = ("phone", "truck_no", "name", "truck_type", "status", "now_city", "trip_from", "trip_to", "free_city",
               "free_city_said", "free_lat", "free_lon", "free_from", "free_likely", "free_to", "when_say", "confidence",
               "conf_level", "wants_return", "return_to", "callback_at", "owner_words", "raw", "call_id", "load_id", "source",
               "created_at", "expires_at")


def save_availability(row: dict) -> None:
    """A copy of one availability row (truckmatch/availability.py keeps the original in SQLite). Written in the background."""
    vals = tuple(bool(row.get(k)) if k == "free_city_said" else row.get(k) for k in _AVAIL_COLS)
    _write((f"INSERT INTO truck_availability ({', '.join(_AVAIL_COLS)}) VALUES ({', '.join(['%s'] * len(_AVAIL_COLS))})",
            vals))


# ------------------------------------------------------------------ the RR agent's check-in calls
def checkin_add(load_id: str, number: str, token: str, chat_key: str, due_at, load: dict, trip: dict) -> bool:
    """A confirmed booking's check-in call, scheduled. False if this booking already has one."""
    import json
    row = _run("""INSERT INTO checkins (load_id, number, token, chat_key, due_at, load, trip) VALUES (%s,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT (load_id, number) DO NOTHING RETURNING id""",
               (load_id, number, token, chat_key, due_at, json.dumps(load, default=str), json.dumps(trip)), "one")
    return bool(row)


def checkins_due(max_late_hours: float = 6) -> list[dict]:
    """Scheduled check-ins whose time has come, and is not more than `max_late_hours` past (an old one is never dialled late)."""
    return _run("""SELECT id, load_id, number, chat_key, load, trip, token, due_at FROM checkins
                   WHERE status='scheduled' AND due_at <= now() AND due_at > now() - make_interval(hours => %s)
                   ORDER BY due_at""", (max_late_hours,), "all") or []


def checkin_mark(checkin_id: int, status: str) -> None:
    _run("UPDATE checkins SET status=%s WHERE id=%s", (status, checkin_id))


def checkin_for_call(load_id: str, number: str) -> dict | None:
    return _run("SELECT * FROM checkins WHERE load_id=%s AND number=%s", (load_id, number), "one")


def checkin_by_token(token: str) -> dict | None:
    return _run("SELECT * FROM checkins WHERE token=%s", (token,), "one")


def checkin_result(checkin_id: int, status: str, place_said: str, here: dict | None, remaining: list | None) -> None:
    import json
    _run("""UPDATE checkins SET status=%s, place_said=%s, here=%s, remaining=%s, done_at=now() WHERE id=%s""",
         (status, place_said, json.dumps(here) if here else None, json.dumps(remaining) if remaining else None, checkin_id))


def checkins_of(chat_phone_digits: str) -> list[dict]:
    """The check-ins asked for from this login's chats, newest first (no road points: they are long)."""
    return _run("""SELECT id, load_id, number, due_at, status, place_said, here, token,
                   (trip->>'from') AS origin, (trip->>'to') AS destination, (trip->>'km') AS km, (trip->>'hours') AS hours
                   FROM checkins WHERE regexp_replace(split_part(chat_key, '#', 1), '\\D', '', 'g') = %s
                   ORDER BY due_at DESC LIMIT 100""", (chat_phone_digits,), "all") or []


def _ukey(phone: str) -> str:
    """The login of a user as the database and the chat files know it: the phone's digits."""
    return "".join(c for c in str(phone or "") if c.isdigit()) or "unknown"


def save_user(user: dict) -> None:
    """A user, when he registers or opens the app (the same login is updated)."""
    _write(("""INSERT INTO users (phone, name, role, company, registered_at) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (phone) DO UPDATE SET name=EXCLUDED.name, role=EXCLUDED.role, company=EXCLUDED.company, last_seen_at=now()""",
            (_ukey(user.get("phone")), user.get("name") or "", user.get("role") or "", user.get("company") or "",
             user.get("registered_at"))))


_NEW_USER = "WITH u AS (INSERT INTO users (phone) VALUES (%(p)s) ON CONFLICT DO NOTHING) "


def _chat_row(phone: str, chat: str) -> None:
    """The user's row and the chat's row, made once (then remembered)."""
    key = (_ukey(phone), chat)
    if key not in _known and _run(_NEW_USER + "INSERT INTO chats (phone, chat) VALUES (%(p)s,%(c)s) ON CONFLICT DO NOTHING",
                                  {"p": key[0], "c": chat}):
        _known.add(key)


def save_message(phone: str, chat: str, who: str, text: str, at: str | None = None) -> None:
    """One chat line of this login's chat. at: when it was said (a line saved earlier, from the old files).
    Written in the background, as one statement."""
    _write(lambda: _save_message(_ukey(phone), chat, who, text[:4000], at))


def _save_message(p: str, chat: str, who: str, text: str, at) -> None:
    a = {"p": p, "c": chat, "who": who, "text": text, "at": at}
    line = "INSERT INTO messages (phone, chat, who, text, at) {} %(p)s,%(c)s,%(who)s,%(text)s,COALESCE(%(at)s::timestamptz, now())"
    if (p, chat) in _known:                     # the chat is there: its time moves and the line goes in (if it is still there)
        if _run("WITH c AS (UPDATE chats SET updated_at=now(), deleted_at=NULL WHERE phone=%(p)s AND chat=%(c)s RETURNING 1) "
                + line.format("SELECT") + " WHERE EXISTS (SELECT 1 FROM c)", a, "count"):
            return
        _known.discard((p, chat))
    if _run(_NEW_USER + ", m AS (" + line.format("VALUES (") + ")) "
            "INSERT INTO chats (phone, chat) VALUES (%(p)s,%(c)s) ON CONFLICT (phone, chat) DO UPDATE SET updated_at=now(), deleted_at=NULL", a):
        _known.add((p, chat))


def save_chat(phone: str, chat: str, title: str, state: dict | None, load: dict | None = None) -> None:
    """The chat's state after a message: its title, its load and the whole saved state. Written in the background."""
    import json
    a = {"p": _ukey(phone), "c": chat, "title": title or "New chat", "company": (load or {}).get("company", "") or "",
         "load": (load or {}).get("load_id"), "state": json.dumps(state, ensure_ascii=False, default=str) if state else None}
    _write(lambda: _save_chat(a))


def _save_chat(a: dict) -> None:
    key = (a["p"], a["c"])
    if _run(("" if key in _known else _NEW_USER) +
            """INSERT INTO chats (phone, chat, title, company, load_id, state) VALUES (%(p)s,%(c)s,%(title)s,%(company)s,%(load)s,%(state)s)
               ON CONFLICT (phone, chat) DO UPDATE SET title=EXCLUDED.title, company=EXCLUDED.company, load_id=EXCLUDED.load_id,
               state=EXCLUDED.state, updated_at=now(), deleted_at=NULL""", a):
        _known.add(key)


def archive_chat(phone: str, chat: str, lines_only: bool = False) -> None:
    """Cleared (the lines) or deleted (the chat) in the app: marked here, never erased."""
    p = _ukey(phone)
    _write(("UPDATE messages SET archived_at=now() WHERE phone=%s AND chat=%s AND archived_at IS NULL", (p, chat)))
    if not lines_only:
        _write(("UPDATE chats SET deleted_at=now() WHERE phone=%s AND chat=%s", (p, chat)))


def saved_chats() -> list[dict]:
    """Every chat (not deleted) with its saved state, for a restart: phone digits, chat id, state, when it changed."""
    return _run("SELECT phone, chat, state, updated_at FROM chats WHERE deleted_at IS NULL AND state IS NOT NULL", fetch="all") or []


def backfill_chats(folder) -> int:
    """The chats saved as files before the database: copied in once (a chat that already has lines here is left alone).
    Returns the number of lines copied."""
    import json
    from pathlib import Path
    if not available():
        return 0
    n = 0
    for f in sorted(Path(folder).glob("*/*.jsonl")):
        phone, chat = f.parent.name, f.stem
        if _run("SELECT 1 FROM messages WHERE phone=%s AND chat=%s LIMIT 1", (phone, chat), "one"):
            continue
        meta = {}
        try:
            meta = json.loads(f.with_suffix(".json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        _chat_row(phone, chat)
        loads = meta.get("loads") or []
        _run("UPDATE chats SET title=%s, company=%s, load_id=%s, state=%s, created_at=COALESCE(%s::timestamptz, created_at) "
             "WHERE phone=%s AND chat=%s",
             (meta.get("title") or "New chat", ((loads[-1]["load"] if loads else {}) or {}).get("company", "") or "",
              (loads[-1]["load"]["load_id"] if loads else None), json.dumps(meta, ensure_ascii=False, default=str) if meta else None,
              meta.get("created"), phone, chat))
        try:
            lines = f.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        rows = []
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("text"):
                rows.append((phone, chat, r.get("who", ""), str(r["text"])[:4000], r.get("at")))
        _many("INSERT INTO messages (phone, chat, who, text, at) VALUES (%s,%s,%s,%s,COALESCE(%s::timestamptz, now()))", rows)
        n += len(rows)
    return n


def user_chats(phone: str, include_deleted: bool = False) -> list[dict]:
    """The chats of this login, newest first, with how many lines each has."""
    return _run("""SELECT c.chat, c.title, c.company, c.load_id, c.created_at, c.updated_at, c.deleted_at,
                   (SELECT count(*) FROM messages m WHERE m.phone=c.phone AND m.chat=c.chat) AS lines
                   FROM chats c WHERE c.phone=%s AND (%s OR c.deleted_at IS NULL) ORDER BY c.updated_at DESC""",
                (_ukey(phone), include_deleted), "all") or []


def chat_messages(phone: str, chat: str, limit: int = 500, include_cleared: bool = False) -> list[dict]:
    """The lines of one chat of this login, oldest first."""
    return _run("""SELECT who, text, at, archived_at FROM (
                       SELECT * FROM messages WHERE phone=%s AND chat=%s AND (%s OR archived_at IS NULL)
                       ORDER BY at DESC, id DESC LIMIT %s) t ORDER BY at, id""",
                (_ukey(phone), chat, include_cleared, limit), "all") or []


# ------------------------------------------------------------------ reading (for the next upgrades)
def _city(x: str) -> str:
    return " ".join((x or "").lower().split())


def route_history(origin: str, destination: str, company: str = "", limit: int = 10) -> dict:
    """What this route cost last time: the latest bookings and the price per ton (last, average, lowest, highest)."""
    args = (_city(origin), _city(destination), company or "", company or "", limit)
    rows = _run("""SELECT booked_at, company, load_id, weight_tonnes, truck_size, price_inr, price_per_ton, truck_owner_number
                   FROM bookings WHERE lower(origin)=%s AND lower(destination)=%s AND (%s = '' OR company=%s)
                   ORDER BY booked_at DESC LIMIT %s""", args, "all") or []
    ppt = [r["price_per_ton"] for r in rows if r["price_per_ton"]]
    return {"origin": origin, "destination": destination, "company": company, "bookings": rows,
            "last_price_inr": rows[0]["price_inr"] if rows else None,
            "last_price_per_ton": ppt[0] if ppt else None,
            "avg_price_per_ton": round(sum(ppt) / len(ppt), 2) if ppt else None,
            "min_price_per_ton": min(ppt) if ppt else None, "max_price_per_ton": max(ppt) if ppt else None}


def owner_history(number: str, limit: int = 5) -> dict:
    """A truck owner's earlier calls: how each ended and what he said (his lines), newest first."""
    calls = _run("""SELECT id, started_at, stage, company, load_id, result, booked, price_inr, price_per_ton
                    FROM calls WHERE number=%s ORDER BY started_at DESC LIMIT %s""", (number, limit), "all") or []
    for c in calls:
        c["owner_said"] = [r["text"] for r in _run("SELECT text FROM call_turns WHERE call_row=%s AND who='owner' ORDER BY n",
                                                   (c["id"],), "all") or []]
    return {"number": number, "calls": calls, "last_owner_said": calls[0]["owner_said"] if calls else []}


def list_calls(load_id: str = "", number: str = "", company: str = "", result: str = "", limit: int = 50) -> list[dict]:
    return _run("""SELECT id, started_at, ended_at, number, stage, company, load_id, result, booked, price_inr, price_per_ton,
                   big_truck, duration_secs FROM calls
                   WHERE (%s='' OR load_id=%s) AND (%s='' OR number=%s) AND (%s='' OR company=%s) AND (%s='' OR result ILIKE %s)
                   ORDER BY started_at DESC LIMIT %s""",
                (load_id, load_id, number, number, company, company, result, f"%{result}%", limit), "all") or []


def call_turns(call_row: int) -> list[dict]:
    return _run("SELECT n, who, text, at_secs, why, meta FROM call_turns WHERE call_row=%s ORDER BY n", (call_row,), "all") or []


def call_trace(call_row: int) -> dict | None:
    """The whole recorded conversation of one call (what the voice laptop saved)."""
    row = _run("SELECT trace FROM call_traces WHERE call_row=%s", (call_row,), "one")
    return row["trace"] if row else None


def summary(company: str = "") -> dict:
    """The calls organised: how many, how they ended, how many booked, the average price per ton."""
    rows = _run("""SELECT company, stage, count(*) AS calls, count(*) FILTER (WHERE booked) AS booked,
                   round(avg(price_per_ton) FILTER (WHERE booked)::numeric, 2) AS avg_price_per_ton
                   FROM calls WHERE (%s='' OR company=%s) GROUP BY company, stage ORDER BY company, stage""",
                (company, company), "all") or []
    ends = _run("""SELECT result, count(*) AS calls FROM calls WHERE (%s='' OR company=%s) GROUP BY result ORDER BY calls DESC""",
                (company, company), "all") or []
    return {"by_company": rows, "by_result": ends}
