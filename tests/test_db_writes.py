"""How the database is written: in the background and in order, connections reused, each chat's rows made once, an old
database converted (whole rupees, call traces in their own table) and the database as the main copy of the chats, the
files a backup. Needs PostgreSQL (see test_db.py); skipped without it, except the one with the database down."""
import json
import time
from datetime import date

import pytest

psycopg = pytest.importorskip("psycopg")

from truckmatch import chat_record, db
from tests.test_db import TEST, _load, pg  # noqa: F401  (pg: the test database)


def test_a_chat_line_does_not_wait_and_a_read_sees_it(pg):
    t = time.perf_counter()
    for i in range(30):
        db.save_message("+919800000030", "w1", "user", f"line {i}")
    queued = time.perf_counter() - t
    rows = db.chat_messages("919800000030", "w1")                       # a read waits for the writes before it
    assert [r["text"] for r in rows] == [f"line {i}" for i in range(30)]
    assert queued < 0.5                                                 # 30 lines queued without touching the database
    assert db._run("SELECT count(*) AS n FROM users WHERE phone='919800000030'", fetch="one")["n"] == 1
    assert db._run("SELECT count(*) AS n FROM chats WHERE chat='w1'", fetch="one")["n"] == 1


def test_connections_are_reused_and_a_known_chat_is_not_made_again(pg, monkeypatch):
    made = []
    real = db._connect
    monkeypatch.setattr(db, "_connect", lambda: made.append(1) or real())
    db.save_message("+919800000031", "w2", "user", "first")
    db.flush()
    assert ("919800000031", "w2") in db._known
    for i in range(40):
        db.save_message("+919800000031", "w2", "user", f"more {i}")
        db.save_chat("+919800000031", "w2", "Pune → Chennai", {"title": "x", "updated": "2026-12-29T10:00:00"})
    db.flush()
    assert len(made) <= db.POOL_MAX                                     # not one connection per write
    assert len(db.chat_messages("919800000031", "w2")) == 41


def test_a_chat_row_removed_behind_its_back_is_made_again(pg):
    db.save_message("+919800000032", "w3", "user", "one")
    db.flush()
    db._run("DELETE FROM chats WHERE chat='w3'")
    db.save_message("+919800000032", "w3", "user", "two")
    db.flush()
    assert db._run("SELECT count(*) AS n FROM chats WHERE chat='w3'", fetch="one")["n"] == 1
    assert [r["text"] for r in db.chat_messages("919800000032", "w3")] == ["one", "two"]  # no line lost or doubled


def test_a_call_keeps_whole_rupees_and_its_trace_apart(pg):
    db.save_load(_load("WR1"))
    row = db.call_started({"number": "+919811100001", "load": _load("WR1").to_dict(), "stage": "call"})
    db.call_finished(row, "+919811100001", "booked", True, 61599.6, turns=[{"who": "owner", "text": "हाँ", "t": 1}],
                     load=_load("WR1").to_dict(), trace={"call_id": "t-1"})
    c = db.list_calls(load_id="WR1")[0]
    assert c["price_inr"] == 61600 and isinstance(c["price_inr"], int)
    assert db.call_trace(c["id"]) == {"call_id": "t-1"}
    cols = {r["column_name"] for r in db._run("SELECT column_name FROM information_schema.columns WHERE table_name='calls'",
                                               fetch="all")}
    assert "trace" not in cols


def test_an_old_database_is_converted_without_losing_anything(monkeypatch):
    try:
        old = psycopg.connect(TEST.rsplit("/", 1)[0] + "/postgres", autocommit=True, connect_timeout=2)
    except Exception:
        pytest.skip("PostgreSQL is not running")
    with old:
        old.execute("DROP DATABASE IF EXISTS truckmatch_old WITH (FORCE)")
        old.execute("CREATE DATABASE truckmatch_old")
    url = TEST.rsplit("/", 1)[0] + "/truckmatch_old"
    with psycopg.connect(url, autocommit=True) as c:                    # the tables as they were before
        c.execute("""CREATE TABLE loads (load_id TEXT PRIMARY KEY, company TEXT NOT NULL DEFAULT '', phone TEXT NOT NULL DEFAULT '',
                     origin TEXT NOT NULL, destination TEXT NOT NULL, weight_tonnes DOUBLE PRECISION NOT NULL,
                     truck_type TEXT NOT NULL DEFAULT '', truck_size TEXT NOT NULL DEFAULT '', truck_wheels TEXT NOT NULL DEFAULT '',
                     truck_feet TEXT NOT NULL DEFAULT '', material TEXT NOT NULL DEFAULT '', pickup_date DATE,
                     budget_inr DOUBLE PRECISION, state TEXT NOT NULL DEFAULT 'posted', agreed_price_inr DOUBLE PRECISION,
                     price_per_ton DOUBLE PRECISION, booked_number TEXT NOT NULL DEFAULT '',
                     created_at TIMESTAMPTZ NOT NULL DEFAULT now(), booked_at TIMESTAMPTZ);
                     CREATE TABLE calls (id BIGSERIAL PRIMARY KEY, load_id TEXT REFERENCES loads(load_id) ON DELETE SET NULL,
                     number TEXT NOT NULL, stage TEXT NOT NULL DEFAULT 'call', company TEXT NOT NULL DEFAULT '',
                     requested_by TEXT NOT NULL DEFAULT '', started_at TIMESTAMPTZ NOT NULL DEFAULT now(), ended_at TIMESTAMPTZ,
                     result TEXT NOT NULL DEFAULT 'dialling', booked BOOLEAN NOT NULL DEFAULT FALSE, price_inr DOUBLE PRECISION,
                     price_per_ton DOUBLE PRECISION, big_truck INTEGER NOT NULL DEFAULT 0, duration_secs DOUBLE PRECISION,
                     call_id TEXT NOT NULL DEFAULT '', trace JSONB, owner_cap_inr DOUBLE PRECISION);
                     CREATE VIEW bookings AS SELECT c.id AS call_row, c.price_inr FROM calls c WHERE c.booked;""")
        c.execute("INSERT INTO loads (load_id, origin, destination, weight_tonnes, budget_inr, agreed_price_inr) "
                  "VALUES ('O1','pune','chennai',25,40580.4,38549.5)")
        c.execute("""INSERT INTO calls (load_id, number, booked, price_inr, owner_cap_inr, trace)
                     VALUES ('O1','+919811100002',TRUE,38549.5,40000.2,'{"call_id":"old-1"}')""")
    monkeypatch.setattr(db, "URL", url)
    monkeypatch.setattr(db, "ENABLED", True)
    monkeypatch.setattr(db, "_ready", False)
    monkeypatch.setattr(db, "_failed_at", 0.0)
    try:
        assert db.available()
        load = db._run("SELECT budget_inr, agreed_price_inr FROM loads", fetch="one")
        call = db._run("SELECT id, price_inr, owner_cap_inr FROM calls", fetch="one")
        assert load == {"budget_inr": 40580, "agreed_price_inr": 38550}
        assert call["price_inr"] == 38550 and call["owner_cap_inr"] == 40000
        assert db.call_trace(call["id"]) == {"call_id": "old-1"}
        assert db.route_history("pune", "chennai")["last_price_inr"] == 38550       # the bookings view made again
        monkeypatch.setattr(db, "_ready", False)
        assert db.available()                                           # a second start changes nothing
        assert db.call_trace(call["id"]) == {"call_id": "old-1"}
    finally:
        db._drop_pool()
        with psycopg.connect(TEST.rsplit("/", 1)[0] + "/postgres", autocommit=True) as c:
            c.execute("DROP DATABASE IF EXISTS truckmatch_old WITH (FORCE)")


def _state(title, updated, load_id="CR1"):
    L = _load(load_id).to_dict()
    L["pickup_date"] = date.today().isoformat()
    return {"chat": "c1", "title": title, "updated": updated, "draft": None, "pending": None,
            "loads": [{"load": L, "lang": "en", "state": "quoted", "price": None, "booked_truck": None, "calls": []}]}


def test_the_database_is_the_main_copy_and_a_newer_file_wins(pg, monkeypatch, tmp_path):
    monkeypatch.setattr(chat_record, "DIR", tmp_path)
    db.save_chat("+919800000040", "c1", "from the database", _state("from the database", "2026-12-29T10:00:00"))
    db.save_chat("+919800000041", "c1", "only in the database", _state("only in the database", "2026-12-29T10:00:00", "CR2"))
    (tmp_path / "919800000040").mkdir()
    (tmp_path / "919800000040" / "c1.json").write_text(json.dumps(_state("older file", "2026-12-29T09:00:00")), encoding="utf-8")
    (tmp_path / "919800000042").mkdir()
    (tmp_path / "919800000042" / "c1.json").write_text(json.dumps(_state("only in a file", "2026-12-29T09:00:00", "CR3")),
                                                       encoding="utf-8")
    got = {p: rec["title"] for p, _, rec in chat_record.load_all()}
    assert got == {"919800000040": "from the database", "919800000041": "only in the database", "919800000042": "only in a file"}
    assert chat_record.load_all()[0][2]["loads"][0]["load"].load_id == "CR1"       # usable Load objects

    (tmp_path / "919800000040" / "c1.json").write_text(json.dumps(_state("newer file", "2026-12-29T11:00:00")), encoding="utf-8")
    assert {p: rec["title"] for p, _, rec in chat_record.load_all()}["919800000040"] == "newer file"   # the database was down


def test_chat_lines_and_the_chat_list_come_from_the_database(pg, monkeypatch, tmp_path):
    monkeypatch.setattr(chat_record, "DIR", tmp_path)
    chat_record.write_line("+919800000050", "c9", "user", "hello")
    chat_record.write_line("+919800000050", "c9", "system", "hi")
    (tmp_path / "919800000050" / "c9.jsonl").unlink()                   # the backup file gone: the database still has it
    assert [r["text"] for r in chat_record.read_lines("+919800000050", "c9")] == ["hello", "hi"]
    db.save_chat("+919800000050", "c9", "Pune → Chennai", _state("Pune → Chennai", "2026-12-29T10:00:00"))
    assert [c["title"] for c in chat_record.list_chats("+919800000050")] == ["Pune → Chennai"]


def test_a_database_that_is_down_never_slows_the_chat(monkeypatch, tmp_path):
    monkeypatch.setattr(chat_record, "DIR", tmp_path)
    monkeypatch.setattr(db, "URL", "postgresql://localhost:1/nothing")  # nothing listens there
    monkeypatch.setattr(db, "ENABLED", True)
    monkeypatch.setattr(db, "_ready", False)
    monkeypatch.setattr(db, "_failed_at", 0.0)
    t = time.perf_counter()
    for i in range(50):
        chat_record.write_line("+919800000060", "d1", "user", f"line {i}")
    assert time.perf_counter() - t < 1.0                                # the writes are queued, the chat goes on
    db.flush(10)
    assert len(chat_record.read_lines("+919800000060", "d1")) == 50     # the file backup has every line
