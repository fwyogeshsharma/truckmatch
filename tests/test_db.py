"""The local PostgreSQL: loads, calls with every line said, bookings and the price per ton of a route. Uses its own database
(truckmatch_test, created and dropped here); skipped if PostgreSQL is not running."""
import asyncio
import os
from datetime import date

import pytest

psycopg = pytest.importorskip("psycopg")

from truckmatch import api, db
from truckmatch.calls import CallQueue
from truckmatch.schemas import Load

SERVER = os.environ.get("TRUCKMATCH_TEST_PG", "postgresql://localhost:5433")      # another server: e.g. a Docker one
ADMIN = SERVER + "/postgres"
TEST = SERVER + "/truckmatch_test"


@pytest.fixture()
def pg(monkeypatch):
    try:
        with psycopg.connect(ADMIN, autocommit=True, connect_timeout=2) as c:
            c.execute("DROP DATABASE IF EXISTS truckmatch_test")
            c.execute("CREATE DATABASE truckmatch_test")
    except Exception:
        pytest.skip("PostgreSQL is not running on port 5433")
    monkeypatch.setattr(db, "URL", TEST)
    monkeypatch.setattr(db, "ENABLED", True)
    monkeypatch.setattr(db, "_ready", False)
    monkeypatch.setattr(db, "_failed_at", 0.0)
    assert db.available()
    yield
    with psycopg.connect(ADMIN, autocommit=True) as c:
        c.execute("DROP DATABASE IF EXISTS truckmatch_test WITH (FORCE)")


def _load(load_id="DB1", weight=25):
    return Load(load_id, "S1", "Ravi", "+919800000001", "pune", "chennai", weight, "open_body", date.today(),
                material="paint and putty", company="Berger", truck_size="25 ton", truck_wheels="12 wheel")


TURNS = [{"who": "agent", "text": "नमस्ते जी", "t": 0.5}, {"who": "owner", "text": "हाँ बताइए", "t": 3.0},
         {"who": "owner", "text": "बासठ हज़ार लगेगा", "t": 9.0}]


def _call(monkeypatch, L, number, result, booked, price, turns=TURNS):
    q = CallQueue()
    monkeypatch.setattr(api, "call_queue", q)
    q.put([{"number": number, "load": L.to_dict(), "stage": "call"}], requester="+919800000001#t1")
    asyncio.run(api.next_call())

    async def tell(*a, **k):
        pass
    monkeypatch.setattr(api, "_tell", tell)
    asyncio.run(api.call_result(api.CallResult(number=number, result=result, booked=booked, price=price, turns=turns,
                                                duration_secs=40, call_id="c1")))


def test_a_booked_call_keeps_the_price_the_price_per_ton_and_every_line(pg, monkeypatch):
    L = _load()
    db.save_load(L)
    _call(monkeypatch, L, "+919811122233", "booked", True, 61600)
    h = db.route_history("Pune", "Chennai", "Berger")
    assert h["last_price_inr"] == 61600 and h["last_price_per_ton"] == 2464.0 and h["avg_price_per_ton"] == 2464.0
    assert h["bookings"][0]["truck_owner_number"] == "+919811122233" and h["bookings"][0]["truck_size"] == "25 ton"
    o = db.owner_history("+919811122233")
    assert o["last_owner_said"] == ["हाँ बताइए", "बासठ हज़ार लगेगा"] and o["calls"][0]["booked"] is True
    row = db.list_calls(load_id="DB1")[0]
    assert [t["who"] for t in db.call_turns(row["id"])] == ["agent", "owner", "owner"] and row["duration_secs"] == 40
    assert db.summary()["by_company"][0]["booked"] == 1


def test_the_price_per_ton_of_a_route_over_several_bookings(pg, monkeypatch):
    for i, (w, price) in enumerate(((25, 60000), (20, 56000), (10, 30000))):
        L = _load(f"DB{i}", w)
        db.save_load(L)
        _call(monkeypatch, L, f"+91981112223{i}", "booked", True, price)
    _call(monkeypatch, _load("DB9"), "+919811122239", "declined", False, None, turns=[])      # not a booking: not in the history
    h = db.route_history("pune", "chennai")
    assert [b["price_per_ton"] for b in h["bookings"]] == [3000.0, 2800.0, 2400.0]             # newest first
    assert h["last_price_per_ton"] == 3000.0 and h["min_price_per_ton"] == 2400.0 and h["max_price_per_ton"] == 3000.0
    assert h["avg_price_per_ton"] == 2733.33
    assert db.route_history("Delhi", "Mumbai")["bookings"] == [] and db.route_history("Pune", "Chennai", "Raydean")["bookings"] == []
    assert {r["result"] for r in db.list_calls(result="declin")} == {"declined"}


def test_chat_lines_are_kept_and_a_broken_database_never_stops_the_app(pg, monkeypatch):
    db.save_message("+919800000001", "t1", "user", "Pune to Chennai 25 ton")
    assert db._run("SELECT count(*) AS n FROM messages", fetch="one")["n"] == 1
    monkeypatch.setattr(db, "URL", "postgresql://localhost:1/none")
    monkeypatch.setattr(db, "_ready", False)
    db.save_message("+919800000001", "t1", "user", "x")                                         # no database: no error
    assert db.route_history("Pune", "Chennai")["bookings"] == [] and db.owner_history("+919811122233")["calls"] == []


def test_the_whole_conversation_from_the_voice_laptop_is_kept_with_what_was_understood(pg, monkeypatch):
    L = _load("DBX")
    db.save_load(L)
    turns = [{"who": "agent", "text": "पुणे से चेन्नई का लोड है", "t": 0.4, "why": "opening offer"},
             {"who": "owner", "text": "कितना दोगे", "t": 4.0, "meta": {"understood": {"decision": "unclear", "amount": None}}},
             {"who": "agent", "text": "इकसठ हज़ार छह सौ रुपये", "t": 6.0, "why": "owner asked: rate"}]
    trace = {"call_id": "c-77", "turns": [{"n": 1}], "events": [], "load": L.to_dict(), "stage": "call"}
    q = CallQueue()
    monkeypatch.setattr(api, "call_queue", q)
    q.put([{"number": "+919811122244", "load": L.to_dict(), "stage": "call"}], requester="+919800000001#t1")
    asyncio.run(api.next_call())

    async def tell(*a, **k):
        pass
    monkeypatch.setattr(api, "_tell", tell)
    asyncio.run(api.call_result(api.CallResult(number="+919811122244", result="declined", turns=turns, trace=trace, call_id="c-77")))
    row = db.list_calls(number="+919811122244")[0]
    t = db.call_turns(row["id"])
    assert [x["why"] for x in t] == ["opening offer", "", "owner asked: rate"]
    assert t[1]["meta"]["understood"]["decision"] == "unclear"
    assert db.call_trace(row["id"])["call_id"] == "c-77"


def test_a_late_report_is_filed_once_with_its_load_and_does_not_touch_the_calls_now_on(pg, monkeypatch):
    L = _load("DBL", 20)
    db.save_load(L)
    q = CallQueue()
    monkeypatch.setattr(api, "call_queue", q)
    q.put([{"number": "+919800000555", "load": L.to_dict(), "stage": "call"}], requester="u")
    q.take()                                                                              # another call is on now
    body = dict(number="+919811122255", result="booked", booked=True, price=56000, call_id="c-old", late=True,
                turns=TURNS, trace={"load": L.to_dict(), "stage": "call"})
    for _ in range(2):                                                                    # sent twice (first answer lost)
        assert asyncio.run(api.call_result(api.CallResult(**body)))["saved"]
    assert q._out is not None                                                             # the call that is on was not ended
    rows = db.list_calls(number="+919811122255")
    assert len(rows) == 1 and rows[0]["price_per_ton"] == 2800.0 and len(db.call_turns(rows[0]["id"])) == 3


def _booked(monkeypatch, load_id, number, price, weight=25, days_ago=0, origin="pune", destination="chennai"):
    L = Load(load_id, "S1", "Ravi", "+919800000001", origin, destination, weight, "open_body", date.today(), company="Berger")
    db.save_load(L)
    _call(monkeypatch, L, number, "booked", True, price)
    if days_ago:
        db._run("UPDATE calls SET ended_at = now() - make_interval(days => %s) WHERE load_id=%s", (days_ago, load_id))
    return L


def test_an_owners_last_agreed_price_on_the_route_in_90_days_is_his_ceiling(pg, monkeypatch):
    _booked(monkeypatch, "C1", "+919811100001", 10000, 25)
    cap = db.owner_price_cap("+919811100001", "Pune", "Chennai", 25)
    assert cap["amount"] == 10000 and cap["per_ton"] == 400.0 and cap["last_price"] == 10000
    assert db.owner_price_cap("+919811100001", "Pune", "Chennai", 20)["amount"] == 8000            # per ton, for this weight
    assert db.owner_price_cap("+919811100001", "Pune", "Delhi", 25) is None                        # another route: not comparable
    assert db.owner_price_cap("+919811100002", "Pune", "Chennai", 25) is None                      # another owner
    _booked(monkeypatch, "C2", "+919811100003", 9000, 25, days_ago=120)
    assert db.owner_price_cap("+919811100003", "Pune", "Chennai", 25) is None                      # older than 3 months
    _booked(monkeypatch, "C3", "+919811100004", 12000, 25, days_ago=40)
    _booked(monkeypatch, "C4", "+919811100004", 11000, 25, days_ago=5)
    assert db.owner_price_cap("+919811100004", "Pune", "Chennai", 25)["amount"] == 11000           # the newest one counts


def test_the_call_to_that_owner_carries_the_ceiling_and_the_load_provider_is_told(pg, monkeypatch):
    _booked(monkeypatch, "C5", "+919811100005", 10000, 25)
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)
    monkeypatch.setattr(api, "_tell", tell)
    L = _load("C6")
    db.save_load(L)
    q = CallQueue()
    monkeypatch.setattr(api, "call_queue", q)
    q.put([{"number": "+919811100005", "load": L.to_dict(), "stage": "call"}], requester="+919800000001#t1")
    item = asyncio.run(api.next_call())
    assert item["owner_cap"]["amount"] == 10000 and any("agreed ₹10,000" in t and "most the agent will give him now is ₹10,000" in t for t in told)
    assert db._run("SELECT owner_cap_inr FROM calls WHERE load_id='C6'", fetch="one")["owner_cap_inr"] == 10000
    q.put([{"number": "+919811100006", "load": L.to_dict(), "stage": "call"}], requester="+919800000001#t1")
    assert "owner_cap" not in asyncio.run(api.next_call())                                       # a new owner: no ceiling


def test_the_agent_never_goes_above_the_owners_ceiling():
    from truckmatch.calls import build_deal
    load = {**_load("C7").to_dict(), "pickup_date": date.today().isoformat()}
    free, _ = build_deal(load, "+919811100007")
    capped, tid = build_deal(load, "+919811100007", owner_cap=20000)
    deal = next(iter(capped.deals.values()))
    th = deal.threads[tid]
    assert deal.ceiling == 20000 and th.offer <= 20000
    assert next(iter(free.deals.values())).ceiling > 20000                                       # without the cap it is higher
    capped.carrier_reply(tid, "पचास हज़ार लगेगा")                                                  # he asks 50k: never above 20k
    assert th.offer <= 20000 and th.state != "booked" and deal.state != "booked"


# ------------------------------------------------------------------ chats kept per login
def test_every_chat_line_is_kept_under_the_login_and_a_user_sees_only_his_own(pg):
    from truckmatch import chat_record
    db.save_user({"phone": "+919800000010", "name": "Ravi", "role": "load_provider", "company": "Berger"})
    chat_record.write_line("+919800000010", "t1", "user", "Pune to Chennai 25 ton")
    chat_record.write_line("+919800000010", "t1", "system", "Truck size for this load: 25 ton.")
    chat_record.write_line("+919800000011", "t1", "user", "someone else's line")
    mine = db.chat_messages("919800000010", "t1")
    assert [m["text"] for m in mine] == ["Pune to Chennai 25 ton", "Truck size for this load: 25 ton."]
    assert [m["who"] for m in mine] == ["user", "system"]
    assert [c["chat"] for c in db.user_chats("+919800000010")] == ["t1"] and db.user_chats("+919800000010")[0]["lines"] == 2
    assert [m["text"] for m in db.chat_messages("+919800000011", "t1")] == ["someone else's line"]
    assert db._run("SELECT name, company FROM users WHERE phone='919800000010'", fetch="one") == {"name": "Ravi", "company": "Berger"}


def test_the_chats_state_title_and_load_are_kept_and_clear_and_delete_only_mark(pg, monkeypatch, tmp_path):
    from truckmatch import chat_record
    monkeypatch.setattr(chat_record, "DIR", tmp_path)
    L = _load("CH1")
    deal = type("D", (), {"load": L, "lang": "en", "state": "quoted", "price": None, "booked_truck": None, "calls": []})()
    chat_record.write_line("+919800000020", "t1", "user", "hello")
    chat_record.save("+919800000020", "t1", "Pune → Chennai", None, {"missing": ["goods missing"]}, [deal])
    row = db.user_chats("+919800000020")[0]
    assert row["title"] == "Pune → Chennai" and row["company"] == "Berger" and row["load_id"] == "CH1"
    assert db._run("SELECT state->'pending'->'missing'->>0 AS m FROM chats WHERE chat='t1'", fetch="one")["m"] == "goods missing"
    chat_record.archive("+919800000020", "t1", lines_only=True)                                   # Clear
    assert db.chat_messages("+919800000020", "t1") == [] and len(db.chat_messages("+919800000020", "t1", include_cleared=True)) == 1
    chat_record.archive("+919800000020", "t1")                                                    # Delete
    assert db.user_chats("+919800000020") == [] and len(db.user_chats("+919800000020", include_deleted=True)) == 1
    chat_record.write_line("+919800000020", "t1", "user", "back again")                           # the same chat id used again
    assert len(db.user_chats("+919800000020")) == 1


def test_chats_saved_as_files_before_the_database_are_copied_in_once(pg, tmp_path):
    d = tmp_path / "919800000030"
    d.mkdir()
    (d / "old1.jsonl").write_text('{"at": "2026-12-01T10:00:00", "who": "user", "text": "Delhi to Meerut 12 ton"}\n'
                                  '{"at": "2026-12-01T10:00:02", "who": "system", "text": "Quote ready"}\n', encoding="utf-8")
    (d / "old1.json").write_text('{"chat": "old1", "title": "Delhi → Meerut", "created": "2026-12-01T10:00:00", "loads": []}', encoding="utf-8")
    assert db.backfill_chats(tmp_path) == 2
    assert db.backfill_chats(tmp_path) == 0                                                        # not copied twice
    assert [m["text"] for m in db.chat_messages("919800000030", "old1")] == ["Delhi to Meerut 12 ton", "Quote ready"]
    assert db.user_chats("919800000030")[0]["title"] == "Delhi → Meerut"
