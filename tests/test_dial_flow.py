"""`call all` calls one owner at a time and notices every way a call can end. The phone is simulated: nothing is dialled."""
import asyncio
import json
import sys
import time
from types import SimpleNamespace

import pytest

if sys.platform != "win32":
    pytest.skip("Phone Link is Windows only", allow_module_level=True)

from voice.agent import dial_watch as dw


class Phone:
    """One phone line. answer: seconds until the owner picks up (None = never); talk: seconds until he hangs up."""

    def __init__(self, answer=0.2, talk=None, end_works_on=1, rings=1.0):
        self.answer, self.talk, self.end_works_on, self.rings = answer, talk, end_works_on, rings
        self.t0, self.log, self.presses = None, [], 0

    def _age(self):
        return time.monotonic() - self.t0

    def in_call(self):
        if self.t0 is not None and ((self.answer is None and self._age() > self.rings) or
                                    (self.talk is not None and self._age() > self.answer + self.talk)):
            self.t0 = None
        return self.t0 is not None

    def talking(self):
        return self.in_call() and self.answer is not None and self._age() > self.answer

    def dial(self, number):
        assert not self.in_call(), "dialled while another call was on"
        self.t0 = time.monotonic()
        self.log.append(number)
        return True

    def hang_up_if_on(self):
        if not self.in_call():
            return False
        self.presses += 1
        if self.presses >= self.end_works_on:
            self.t0 = None
        return True


@pytest.fixture
def run(monkeypatch, tmp_path):
    def go(phone, result=None, crash=False):
        class Det:
            on = False

            def poll(self):
                self.on = phone.talking()
                return self.on

        async def pick_route(a):
            return SimpleNamespace(terminate=lambda: None), None, None, "test"

        async def one_call(a, p, i, o, r, e, m, live=None, start_after=0):
            if crash:
                raise RuntimeError("boom")
            end = time.monotonic() + 0.6
            while live() and time.monotonic() < end:
                await asyncio.sleep(0.05)
            (tmp_path / "trace.json").write_text(json.dumps(result or {"thread_state": "open"}))
            return tmp_path
        monkeypatch.setattr(dw, "CallDetector", Det)
        monkeypatch.setattr(dw, "phone_link", phone)
        monkeypatch.setattr(dw, "sim_call", SimpleNamespace(pick_route=pick_route, one_call=one_call))
        monkeypatch.setattr(dw, "add_to_call_list", lambda *x: None)
        monkeypatch.setattr(dw, "LINE_FREE_SECS", 2)
        monkeypatch.setattr(dw, "END_AGAIN_SECS", 0.5)
        monkeypatch.setattr(dw, "DIAL_GRACE_SECS", 1)
        return asyncio.run(dw.handle(SimpleNamespace(start_after=0), "+919800000002", None, None))
    return go


def test_agent_finishes_and_presses_end(run):
    phone = Phone()
    assert run(phone, {"booked": True, "price": 65600, "call_result": "booked"})["booked"]
    assert phone.presses == 1 and not phone.in_call()


def test_owner_hangs_up(run):
    phone = Phone(talk=0.7)
    assert run(phone)["result"] == "hung up before deciding" and not phone.in_call()


def test_end_is_pressed_again_when_it_did_not_work(run):
    phone = Phone(end_works_on=2)
    run(phone)
    assert phone.presses == 2 and not phone.in_call()


def test_line_is_freed_after_a_crash(run):
    phone = Phone()
    assert run(phone, crash=True)["result"] == "call failed" and not phone.in_call()


def test_not_answered(run):
    phone = Phone(answer=None)
    assert run(phone)["result"] == "not answered"


def test_never_dials_over_a_call_that_is_still_on(run):
    phone = Phone(end_works_on=99)
    phone.t0 = time.monotonic() - 1
    assert "still on another call" in run(phone)["result"] and phone.log == []


def test_call_all_goes_one_by_one(monkeypatch):
    numbers, events = ["1", "2", "3"], []

    class Window:
        def __init__(self, n):
            self.n, self.end = n, time.monotonic() + 0.1
            events.append(f"open {n}")

        def poll(self):
            if time.monotonic() < self.end:
                return None
            if f"close {self.n}" not in events:
                events.append(f"close {self.n}")
            return 0

    class Client:
        def __init__(self, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *x): pass

        async def get(self, url):
            if not hasattr(self, "ready"):
                self.ready = True
                return SimpleNamespace(raise_for_status=lambda: None)
            if not numbers:
                raise KeyboardInterrupt
            return SimpleNamespace(json=lambda n=numbers.pop(0): {"number": n})

    async def ok(*x): return True
    real = asyncio.sleep
    monkeypatch.setattr(dw.asyncio, "sleep", lambda s: real(0.02))
    monkeypatch.setattr(dw, "services_ok", ok)
    monkeypatch.setattr(dw, "httpx", SimpleNamespace(AsyncClient=Client, HTTPError=OSError))
    monkeypatch.setattr(dw, "open_agent_window", lambda a, r: Window(r["number"]))
    with pytest.raises(KeyboardInterrupt):
        asyncio.run(dw.listen(SimpleNamespace(backend="http://x")))
    assert events == ["open 1", "close 1", "open 2", "close 2", "open 3", "close 3"]


def test_next_number_is_dialled_5_seconds_after_the_call_ended(monkeypatch, tmp_path):
    waiting = [{"number": "2"}, {"number": "3"}]
    dialled, ended, results, reports = [], [], [], []

    class Client:
        def __init__(self, **k): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *x): pass
        async def get(self, url): return SimpleNamespace(json=lambda: waiting.pop(0) if waiting else {"number": None})

    async def handle(a, number, ears, mouth):
        dialled.append((number, time.monotonic()))
        if number == "2":
            raise RuntimeError("this one fails")
        await asyncio.sleep(0.05)
        a.over = time.monotonic()
        ended.append(a.over)

        async def slow_report():
            await asyncio.sleep(0.3)
            reports.append(number)
        a.later.append(slow_report())
        await asyncio.sleep(0.1)                                 # saving files after the call
        return {"result": "declined"}

    async def ok(*x): return True
    async def tell(backend, body): results.append((body["number"], body["result"]))
    async def prepare(*x): await asyncio.sleep(0.05)
    monkeypatch.setattr(dw, "httpx", SimpleNamespace(AsyncClient=Client, HTTPError=OSError))
    for name, value in {"handle": handle, "services_ok": ok, "report_result": tell, "check_setup": lambda: None,
                        "IDLE_CLOSE_SECS": 0.2, "NEXT_CALL_SECS": 2.3, "ALIVE": tmp_path / "alive",
                        "sim_call": SimpleNamespace(prepare=prepare)}.items():
        monkeypatch.setattr(dw, name, value)
    asyncio.run(dw.agent_window(SimpleNamespace(number="1", request="{}", backend="http://x")))
    assert [n for n, _ in dialled] == ["1", "2", "3"]
    assert results == [("1", "declined"), ("2", "call failed"), ("3", "declined")]
    assert 2.25 < dialled[1][1] - ended[0] < 2.7 and reports == ["1", "3"]
