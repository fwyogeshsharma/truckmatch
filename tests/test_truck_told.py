"""The owner tells his truck size before he is asked ("पच्चीस टन, बारह चक्के की गाड़ी है"): it is checked as his answer,
not taken as a question about the load's truck."""
import asyncio

from voice.agent.bot import demo_deal
from voice.agent.brain import TruckMatchBrain
from voice.agent.trace import CallTrace


class _NoLLM:
    online = local = False

    def __init__(self, real):
        self.speak, self.voice = real.speak, real.voice


def _call(lines, company="Berger", size="25 ton", weight=12):
    co, tid = demo_deal("+919800000002")
    L = co.deals["L1"].load
    L.company, L.truck_size, L.weight_tonnes, L.material = company, size, weight, "paint"
    co.llm = _NoLLM(co.llm)
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))
    said, why = [], []

    async def say(text, w=""):
        said.append(text)
        why.append(w)

    async def hang(reason):
        b.ending = True
    b._say, b._hang_up = say, hang
    b.opening = b._drain_mine()

    async def run():
        for t in lines:
            await b._on_owner(t)
    asyncio.run(run())
    return b, said, why


def test_a_right_size_told_first_is_taken_and_not_asked_again():
    b, said, why = _call(["पच्चीस टन, बारह चक्के की गाड़ी है"])
    assert b.truck_ok and "truck right" in why[0] and len(said) == 2 and "कन्फ़र्म" in said[1], (said, why)
    assert "not understood" not in why[1] and b.not_understood == 0
    assert not any("आपकी गाड़ी कितने" in s for s in said)


def test_a_wrong_size_told_first_ends_politely():
    b, said, why = _call(["नौ टन की गाड़ी है"])                   # 9 ton for a 25 ton load
    assert b.call_result == "truck does not match" and b.ending and not b.truck_ok


def test_a_yes_with_his_size_then_goes_to_the_price():
    b, said, why = _call(["हाँ पच्चीस टन की गाड़ी है"])
    assert b.truck_ok and said[-1].startswith("अच्छा, फिर") and said[-1].endswith("में पक्का?"), said


def test_a_question_about_the_truck_is_still_answered():
    b, said, why = _call(["कितने टन की गाड़ी चाहिए"])
    assert not b.truck_ok and "owner asked" in why[0], (said, why)


def test_misheard_ton_words_still_count():
    from truckmatch.companies import sizes_in
    assert sizes_in("नौ टंकी गाड़ी है") == [(9.0, "tonnes")]                # "टन की" heard as "टंकी"
    assert sizes_in("पच्चीस टंग बारह चक्के") == [(25.0, "tonnes"), (12.0, "wheels")]
    b, said, why = _call(["नौ टंकी गाड़ी है"])
    assert b.call_result == "truck does not match"


def test_his_truck_statement_counts_even_with_a_bystanders_question_word():
    from voice.agents.tezzmax.brain import TezzMaxBrain as B
    assert not B._is_question("कौन आया है पच्चीस टन बारह चक्के की गाड़ी है पक्का गाड़ी में आता हूँ")
    assert not B._is_question("मेरी गाड़ी पच्चीस टन की है")
    assert B._is_question("कितने टन की गाड़ी है") and B._is_question("गाड़ी कितने टन की है?") and B._is_question("कौन सा माल है")
