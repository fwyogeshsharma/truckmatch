"""The local model on phone calls: asked only when the rules don't understand a reply to the offer."""
import asyncio
import time

import pytest

from voice import call_settings as cfg
from voice.agent.bot import demo_deal
from voice.agent.brain import TruckMatchBrain
from voice.agent.trace import CallTrace


class FakeLLM:
    online = local = True

    def __init__(self, real, decision, delay=0.0):
        self.speak, self.decision, self.delay, self.asked = real.speak, decision, delay, []

    def understand(self, text, kind, timeout=None):
        self.asked.append(text)
        time.sleep(self.delay)
        return {"decision": self.decision, "amount_inr": None}

    def match_question(self, text):
        return None                                  # not a question it knows


def _call(lines, decision="accept", delay=0.0):
    co, tid = demo_deal("+919800000002")
    co.llm = llm = FakeLLM(co.llm, decision, delay)
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))
    said = []

    async def say(text, why=""):
        said.append(text)

    async def hang(reason):
        b.ending = True

    b._say, b._hang_up = say, hang
    b.opening = b._drain_mine()

    async def run():
        for t in lines:
            await b._on_owner(t)
    asyncio.run(run())
    return b, llm, said


def test_model_yes_only_reads_the_price_back():
    b, llm, said = _call(["गाड़ी भेज दूँगा"])
    assert llm.asked and "पक्का?" in said[-1] and not b.outcome()["booked"]


def test_model_yes_never_books_and_is_not_asked_during_readback():
    b, llm, said = _call(["गाड़ी भेज दूँगा"] * 2)
    assert len(llm.asked) == 1 and not b.outcome()["booked"]
    b, llm, said = _call(["गाड़ी भेज दूँगा", "हाँ पक्का"])
    assert b.outcome()["booked"] and b.outcome()["price"] == 65600


def test_model_counter_holds_the_fixed_price():
    b, llm, said = _call(["गाड़ी भेज दूँगा"], "counter")
    assert "फ़िक्स" in said[-1] and not b.ending


def test_model_no_asks_yes_or_no_and_does_not_hang_up():
    b, llm, said = _call(["गाड़ी भेज दूँगा"], "reject")
    assert "हाँ या नहीं" in said[-1] and not b.ending


@pytest.mark.parametrize("line", ["हाँ चलेगा", "नहीं", "सत्तर हज़ार लगेगा", "कितना टन है", "सुनाई नहीं दे रहा", ""])
def test_model_not_asked_when_rules_understand(line):
    assert _call([line])[1].asked == []


def test_slow_model_falls_back_in_time(monkeypatch):
    monkeypatch.setattr(cfg, "LLM_WAIT_SECS", 0.2)
    co, tid = demo_deal("+919800000002")
    co.llm = FakeLLM(co.llm, "accept", delay=0.8)
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))

    async def run():
        t = time.perf_counter()
        r = await b._ask_model("गाड़ी भेज दूँगा")
        return r, time.perf_counter() - t
    r, secs = asyncio.run(run())
    assert r == {} and secs < 0.6
