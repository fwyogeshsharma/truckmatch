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


def _call(lines, decision="accept", delay=0.0, material="paint"):
    co, tid = demo_deal("+919800000002")
    co.deals["L1"].load.material = material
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


def test_only_price_lines_ask_to_confirm():
    for line in ("ट्रक कौन सा चाहिए", "कितने टन का ट्रक चाहिए", "कहाँ से उठाना है", "लोडिंग कब है", "एडवांस कितना मिलेगा"):
        said = _call([line])[2][-1]
        assert "कन्फ़र्म" not in said and said.endswith("।"), said
    assert _call(["ट्रक कौन सा चाहिए"])[2][-1] == "कंटेनर गाड़ी चाहिए।"
    assert _call(["भाड़ा कितना है"])[2][-1].endswith("कन्फ़र्म कीजिए।")
    b, _, said = _call(["ट्रक कौन सा चाहिए", "हाँ"])                       # that "हाँ" only leads to the read-back
    assert "पक्का?" in said[-1] and not b.outcome()["booked"]
    said = _call(["हाँ चलेगा", "ट्रक कौन सा चाहिए"])[2][-1]                 # price being confirmed: ask it again
    assert said.endswith("हाँ या नहीं बोलिए।")


def test_what_and_how_much_is_the_load():
    from truckmatch.llm import T
    from truckmatch.hindi import spoken_facts
    assert _call(["लोड कितना है"])[2][-1] == "बारह टन माल है, कंटेनर गाड़ी चाहिए।"
    assert _call(["लोड क्या है"])[2][-1] == "पेंट का लोड है, बारह टन। पुणे से चेन्नई ले जाना है।"
    assert _call(["माल क्या है"])[2][-1] == "पेंट का माल है, बारह टन।"
    said = _call(["लोड क्या है"], material="general")[2][-1]              # goods not in the record: say so, no guess
    assert said.startswith("बारह टन का लोड है, पुणे से चेन्नई") and "एजेंट" in said and "भाड़ा" not in said
    f = spoken_facts({"material": "Paper  Rolls", "weight": 12, "origin": "Pune", "dest": "Chennai", "open_q": ""})
    assert T["voice"]["q_load"].format(**f).strip() == "पेपर रोल का लोड है, बारह टन। पुणे से चेन्नई ले जाना है।"


def test_no_or_not_free_says_we_will_call_again_and_ends():
    for line in ("नहीं", "no", "आज नहीं", "आज नहीं हो पाएगा", "कल से गाड़ी खाली होगी", "गाड़ी लोड है", "अगले हफ्ते फ्री होगी"):
        b, _, said = _call([line])
        assert said[-1] == "ठीक है सर, हम आपको फिर कभी कॉल करेंगे। धन्यवाद।" and b.ending, line
    b, _, said = _call(["गाड़ी कब खाली होगी"])                              # a question, not "my truck is busy"
    assert "फिर कभी" not in said[-1]
