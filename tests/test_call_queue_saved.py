"""The call queue is saved per user and comes back after a backend restart."""
import asyncio
import json
from datetime import datetime, timedelta

from truckmatch.calls import CallQueue

LOAD = {"load_id": "L1", "origin": "delhi", "destination": "meerut"}


def _q(tmp_path):
    return CallQueue(tmp_path / "q")


def test_waiting_calls_come_back_in_order_after_a_restart(tmp_path):
    q = _q(tmp_path)
    q.put([{"number": "+919876543210", "load": LOAD}, {"number": "+919123456780", "load": LOAD}], requester="+919800000001#a")
    q.put([{"number": "+919988776655", "load": LOAD}], requester="+919800000002#b")
    assert sorted(f.stem for f in (tmp_path / "q").glob("*.json")) == ["919800000001", "919800000002"]   # one per user
    again = _q(tmp_path)
    told = again.load()
    assert told == {"+919800000001#a": (2, 0), "+919800000002#b": (1, 0)}
    assert [again.take()["number"] for _ in range(3)] == ["+919876543210", "+919123456780", "+919988776655"]


def test_the_call_that_was_on_still_gets_its_result_after_a_restart(tmp_path):
    q = _q(tmp_path)
    q.put([{"number": "+919876543210", "load": LOAD}], requester="+919800000001#a")
    q.take()
    again = _q(tmp_path)
    again.load()
    assert again._out["number"] == "+919876543210" and again.requester == "+919800000001#a"


def test_calls_saved_over_an_hour_ago_are_not_made(tmp_path):
    q = _q(tmp_path)
    q.put([{"number": "+919876543210", "load": LOAD}], requester="+919800000001#a")
    f = tmp_path / "q" / "919800000001.json"
    rec = json.loads(f.read_text(encoding="utf-8"))
    rec["saved"] = (datetime.now() - timedelta(hours=2)).isoformat(timespec="seconds")
    f.write_text(json.dumps(rec), encoding="utf-8")
    again = _q(tmp_path)
    assert again.load() == {"+919800000001#a": (0, 1)} and again.take() is None


def test_call_stop_stops_only_that_users_calls(tmp_path):
    q = _q(tmp_path)
    q.put([{"number": "+919876543210", "load": LOAD}], requester="+919800000001#a")
    q.put([{"number": "+919988776655", "load": LOAD}], requester="+919800000002#b")
    assert q.clear("+919800000001") == 1 and [i["number"] for i in q._items] == ["+919988776655"]
    assert [f.stem for f in (tmp_path / "q").glob("*.json")] == ["919800000002"]     # the empty user's file goes


def test_a_restart_tells_the_chat(tmp_path, monkeypatch):
    from truckmatch import api, chat_record
    q = _q(tmp_path)
    q.put([{"number": "+919876543210", "load": LOAD}], requester="+919800000001#a")
    monkeypatch.setattr(api, "call_queue", _q(tmp_path))
    api.restore_calls()
    lines = chat_record.read_lines("+919800000001", "a")
    assert any("1 waiting call(s) are kept" in l["text"] for l in lines) and len(api.call_queue) == 1
