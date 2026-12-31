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
        self.voice = real.voice                      # the agent's spoken lines (voice/agents/<agent>/script.py)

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
    b.truck_ok = True                                # the truck-size question is tested in test_truck_size.py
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
    b.truck_ok = True                                # the truck-size question is tested in test_truck_size.py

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
    b, _, said = _call(["ट्रक कौन सा चाहिए", "हाँ", "हाँ"])                 # a yes, read back once, books
    assert b.outcome()["booked"] and "एजेंट आपको कॉल करके कन्फ़र्म करेगा" in said[-1]
    # a yes only the model heard is asked once ("पक्का?"); a question meanwhile repeats that question
    said = _call(["अरे भाई गाड़ी तो लगा दूँगा मैं", "ट्रक कौन सा चाहिए"], decision="accept")[2][-1]
    assert said.endswith("में कन्फ़र्म कीजिए। हाँ या नहीं बोलिए।")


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
    for line in ("नहीं", "no", "आज नहीं", "आज नहीं हो पाएगा"):
        b, _, said = _call([line])
        assert said[-1] == "ठीक है सर, हम आपको फिर कभी कॉल करेंगे। धन्यवाद।" and b.ending, line
    # Not free now: the call goes on with short questions (where / when free / return load), then a closing line.
    for line in ("कल से गाड़ी खाली होगी", "गाड़ी लोड है", "अगले हफ्ते फ्री होगी"):
        b, _, said = _call([line])
        assert said[-1].endswith("?") and not b.ending and b.free is not None, line
        assert b.outcome()["call_result"] == "truck not free now, call again later"
        b, _, said = _call([line, "बाद में बात करो"])                    # busy: closes at once
        assert said[-1] == "ठीक है सर, हम बाद में कॉल करेंगे। धन्यवाद।" and b.ending, line
    b, _, said = _call(["गाड़ी कब खाली होगी"])                              # a question, not "my truck is busy"
    assert "फिर कभी" not in said[-1]


def test_one_question_on_a_call():
    """A bare yes (may be someone near the owner) gets "अच्छा, फिर ₹X में पक्का?" once; his own figure books at once."""
    for reply in ("हाँ", "हाँ जी ठीक है", "कन्फर्म", "पक्का"):
        b, _, said = _call([reply])
        assert not b.outcome()["booked"] and said[-1].startswith("अच्छा, फिर") and said[-1].endswith("में पक्का?"), reply
        b, _, said = _call([reply, "हाँ"])
        assert b.outcome()["booked"] and len(said) == 2, (reply, said)
        assert said[-1].endswith("हमारा एजेंट आपको कॉल करके कन्फ़र्म करेगा। धन्यवाद।")
    b, _, said = _call(["साठ हजार में कर दूंगा"])                          # below our offer: booked at his figure
    assert b.outcome()["booked"] and b.outcome()["price"] == 60000 and "साठ हज़ार" in said[-1]


def test_owner_insists_on_the_goods():
    """Goods not in the record: said once that our agent tells them; asked again, our agent will call and the call ends."""
    for again in ("पहले माल बताओ क्या है", "माल क्या है", "pehle maal batao", "माल का नाम बताओ"):
        b, _, said = _call(["लोड क्या है", again], material="general")
        assert "माल क्या है, ये हमारा एजेंट कॉल करके बताएगा" in said[-2], said
        assert said[-1] == "ठीक है सर, हमारा एजेंट आपको कॉल करेगा। धन्यवाद।" and b.ending and not b.outcome()["booked"]
    for ask in ("एजेंट को कॉल करने को बोलो", "agent ko call karne ko bolo", "अपने एजेंट से कॉल करवाओ"):
        b, _, said = _call([ask], material="general")
        assert said[-1] == "ठीक है सर, हमारा एजेंट आपको कॉल करेगा। धन्यवाद।" and b.ending, ask
    b, _, said = _call(["लोड क्या है", "माल क्या है"])                     # goods known (paint): just answered
    assert said[-1].startswith("पेंट का माल है") and not b.ending


def test_a_no_inside_a_long_mixed_reply_does_not_end_the_call():
    mixed = "अभी दस मिनट ड्राइवर को फ़ोन करो रह गया नहीं भाई चाय ले आओ"
    b, _, said = _call([mixed], decision="unclear")                 # not sure what he said: say so, repeat the line
    assert not b.ending and said[-1].startswith("माफ़ कीजिए, आपकी बात सुनाई नहीं दी। मैंने कहा था:"), said
    b, _, said = _call([mixed] * 3, decision="unclear")              # after two repeats: the old yes / no question
    assert not b.ending and said[-1].endswith("हाँ या नहीं बोलिए।"), said
    b, _, said = _call(["नहीं भाई"])                                  # a short no still closes politely
    assert b.ending and "फिर कभी कॉल" in said[-1]


def test_pata_nahi_is_not_a_no():
    from truckmatch.llm import classify_reply
    assert classify_reply("पता नहीं भाई")[0] == "unclear" and classify_reply("pata nahi")[0] == "unclear"
