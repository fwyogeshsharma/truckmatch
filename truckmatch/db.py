"""The local PostgreSQL database: loads, calls (with every line said), bookings and chat lines, kept for the next upgrades.

  loads        one row per load posted (route, weight, truck size, company, goods) and what it ended as
  calls        one row per call: the number, the stage (call / book), how it ended, the price and the price per ton
  call_turns   every line of every call, in order: what the truck owner said and what the agent said
  messages     every chat line (what the user said, what the agent said)
  bookings     (view) the booked loads: route, company, price, price per ton, the truck owner's number

The questions it answers: what did this truck owner say last time, at what price did we book this route, how much per ton
did it cost us last time (see route_history / owner_history / list_calls).

If the database is not reachable the app goes on without it: nothing here may stop a call or a chat.
Run it with the Homebrew PostgreSQL 17 on port 5433 (the machine's own PostgreSQL 15 keeps 5432):
  brew services start postgresql@17        createdb -p 5433 -h /tmp truckmatch
"""
from __future__ import annotations

import logging
import os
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

_lock = threading.Lock()
_ready = False
_failed_at = 0.0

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
    budget_inr     DOUBLE PRECISION,
    state          TEXT NOT NULL DEFAULT 'posted',
    agreed_price_inr DOUBLE PRECISION,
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
    price_inr      DOUBLE PRECISION,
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

-- the whole conversation as the voice laptop recorded it (every turn, what was understood, why the agent said each line)
ALTER TABLE calls ADD COLUMN IF NOT EXISTS trace JSONB;
ALTER TABLE calls ADD COLUMN IF NOT EXISTS owner_cap_inr DOUBLE PRECISION;      -- the most this call could pay (from his last deal)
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

CREATE OR REPLACE VIEW bookings AS
SELECT c.id AS call_row, c.ended_at AS booked_at, c.number AS truck_owner_number, c.stage, l.load_id, l.company,
       l.origin, l.destination, l.weight_tonnes, l.truck_size, l.truck_wheels, l.truck_feet, l.material,
       c.price_inr, c.price_per_ton
FROM calls c JOIN loads l USING (load_id)
WHERE c.booked AND c.price_inr IS NOT NULL;
"""


def _connect():
    return psycopg.connect(URL, autocommit=True, connect_timeout=2, row_factory=dict_row)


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
        try:
            with _connect() as c:
                c.execute(SCHEMA)
            _ready = True
            log.info("database ready: %s", URL)
        except Exception as e:                              # not running / not created yet
            _failed_at = time.monotonic()
            log.warning("database not available (%s): the app goes on without it", str(e).splitlines()[0][:120])
    return _ready


def _run(sql: str, args: tuple = (), fetch: str = "") :
    """Runs one statement. fetch: "one" / "all" / "" . Never raises: returns None (or []) if the database fails."""
    if not available():
        return [] if fetch == "all" else None
    try:
        with _connect() as c:
            cur = c.execute(sql, args)
            if fetch == "all":
                return cur.fetchall()
            if fetch == "one":
                return cur.fetchone()
    except Exception:
        global _ready
        _ready = False                                      # e.g. the database was recreated: make the tables again next time
        log.exception("database statement failed")
        return [] if fetch == "all" else None
    return None


def _num(x):
    try:
        return float(x) if x is not None else None
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------ writing
def save_load(L, state: str = "posted") -> None:
    """A load, when it is posted or changed (the same load id is updated)."""
    _run("""INSERT INTO loads (load_id, company, phone, origin, destination, weight_tonnes, truck_type, truck_size, truck_wheels,
                                truck_feet, material, pickup_date, budget_inr, state)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (load_id) DO UPDATE SET company=EXCLUDED.company, truck_type=EXCLUDED.truck_type,
              weight_tonnes=EXCLUDED.weight_tonnes, truck_size=EXCLUDED.truck_size, truck_wheels=EXCLUDED.truck_wheels,
              truck_feet=EXCLUDED.truck_feet, material=EXCLUDED.material, pickup_date=EXCLUDED.pickup_date,
              budget_inr=EXCLUDED.budget_inr""",
         (L.load_id, L.company or "", L.phone or "", L.origin, L.destination, L.weight_tonnes, L.truck_type or "",
          L.truck_size or "", getattr(L, "truck_wheels", "") or "", getattr(L, "truck_feet", "") or "", L.material or "",
          L.pickup_date, _num(getattr(L, "budget_inr", None)), state))


def set_load_state(load_id: str, state: str) -> None:
    _run("UPDATE loads SET state=%s WHERE load_id=%s", (state, load_id))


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
    row = _run("""INSERT INTO calls (load_id, number, stage, company, requested_by, owner_cap_inr) VALUES (%s,%s,%s,%s,%s,%s) RETURNING id""",
               (load.get("load_id") if load else None, item.get("number", ""), item.get("stage", "call"),
                (load or {}).get("company", "") or "", item.get("requester", "") or "",
                _num((item.get("owner_cap") or {}).get("amount"))), fetch="one")
    if row and load.get("load_id") and not _run("SELECT 1 FROM loads WHERE load_id=%s", (load["load_id"],), "one"):
        _run("UPDATE calls SET load_id=NULL WHERE id=%s", (row["id"],))          # a demo load that was never saved
    return row["id"] if row else None


def call_finished(db_id: int | None, number: str, result: str, booked: bool, price, big_truck: int = 0,
                  duration=None, call_id: str = "", turns: list | None = None, load: dict | None = None,
                  trace: dict | None = None) -> None:
    """How a call ended, every line said on it, and (a booking) the price and the price per ton on the load.
    trace: the whole conversation as the voice laptop recorded it. A report sent again (same call_id) fills the same row."""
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
    price = _num(price)
    per_ton = round(price / weight, 2) if price and weight else None
    import json
    _run("""UPDATE calls SET ended_at=now(), result=%s, booked=%s, price_inr=%s, price_per_ton=%s, big_truck=%s,
            duration_secs=%s, call_id=%s, trace=%s WHERE id=%s""",
         (result, bool(booked), price, per_ton, int(big_truck or 0), _num(duration), call_id or "",
          json.dumps(trace, ensure_ascii=False, default=str) if trace else None, db_id))
    for n, t in enumerate(turns or [], 1):
        if t.get("text"):
            _run("INSERT INTO call_turns (call_row, n, who, text, at_secs, why, meta) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                 (db_id, n, t.get("who", ""), str(t["text"])[:4000], _num(t.get("t")), str(t.get("why") or "")[:500],
                  json.dumps(t["meta"], ensure_ascii=False, default=str) if t.get("meta") else None))
    if booked and (load or {}).get("load_id"):
        _run("""UPDATE loads SET state='booked', agreed_price_inr=COALESCE(%s, agreed_price_inr),
                price_per_ton=COALESCE(%s, price_per_ton), booked_number=%s, booked_at=now() WHERE load_id=%s""",
             (price, per_ton, number, load["load_id"]))


def _ukey(phone: str) -> str:
    """The login of a user as the database and the chat files know it: the phone's digits."""
    return "".join(c for c in str(phone or "") if c.isdigit()) or "unknown"


def save_user(user: dict) -> None:
    """A user, when he registers or opens the app (the same login is updated)."""
    _run("""INSERT INTO users (phone, name, role, company, registered_at) VALUES (%s,%s,%s,%s,%s)
            ON CONFLICT (phone) DO UPDATE SET name=EXCLUDED.name, role=EXCLUDED.role, company=EXCLUDED.company, last_seen_at=now()""",
         (_ukey(user.get("phone")), user.get("name") or "", user.get("role") or "", user.get("company") or "",
          user.get("registered_at")))


def _chat_row(phone: str, chat: str) -> None:
    _run("INSERT INTO users (phone) VALUES (%s) ON CONFLICT DO NOTHING", (_ukey(phone),))
    _run("INSERT INTO chats (phone, chat) VALUES (%s,%s) ON CONFLICT DO NOTHING", (_ukey(phone), chat))


def save_message(phone: str, chat: str, who: str, text: str, at: str | None = None) -> None:
    """One chat line of this login's chat. at: when it was said (a line saved earlier, from the old files)."""
    _chat_row(phone, chat)
    _run("INSERT INTO messages (phone, chat, who, text, at) VALUES (%s,%s,%s,%s,COALESCE(%s::timestamptz, now()))",
         (_ukey(phone), chat, who, text[:4000], at))
    _run("UPDATE chats SET updated_at=now(), deleted_at=NULL WHERE phone=%s AND chat=%s", (_ukey(phone), chat))


def save_chat(phone: str, chat: str, title: str, state: dict | None, load: dict | None = None) -> None:
    """The chat's state after a message: its title, its load and the whole saved state."""
    import json
    _chat_row(phone, chat)
    _run("""UPDATE chats SET title=%s, company=%s, load_id=%s, state=%s, updated_at=now(), deleted_at=NULL
            WHERE phone=%s AND chat=%s""",
         (title or "New chat", (load or {}).get("company", "") or "", (load or {}).get("load_id"),
          json.dumps(state, ensure_ascii=False, default=str) if state else None, _ukey(phone), chat))


def archive_chat(phone: str, chat: str, lines_only: bool = False) -> None:
    """Cleared (the lines) or deleted (the chat) in the app: marked here, never erased."""
    _run("UPDATE messages SET archived_at=now() WHERE phone=%s AND chat=%s AND archived_at IS NULL", (_ukey(phone), chat))
    if not lines_only:
        _run("UPDATE chats SET deleted_at=now() WHERE phone=%s AND chat=%s", (_ukey(phone), chat))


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
        for line in lines:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if r.get("text"):
                _run("INSERT INTO messages (phone, chat, who, text, at) VALUES (%s,%s,%s,%s,COALESCE(%s::timestamptz, now()))",
                     (phone, chat, r.get("who", ""), str(r["text"])[:4000], r.get("at")))
                n += 1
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
    row = _run("SELECT trace FROM calls WHERE id=%s", (call_row,), "one")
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
