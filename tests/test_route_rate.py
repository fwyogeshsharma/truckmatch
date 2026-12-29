"""The route rate the user gives is the price told to truck owners; the first call keeps to the route, the load and that
rate. Payment, halting, labour and the other terms are the second call's (or our agent's)."""
import asyncio

import pytest

from truckmatch.calls import build_deal
from truckmatch.ingest import find_money, parse_message
from truckmatch.llm import T

LOAD = dict(load_id="LR1", shipper_id="S1", shipper_name="Ravi", phone="+919800000001", origin="mumbai",
            destination="delhi", weight_tonnes=12, truck_type="open_body", pickup_date="2026-12-30", material="paint")


@pytest.mark.parametrize("text,rupees", [
    ("need truck mumbai to delhi 12 ton paint 40000", 40000), ("rate 40000", 40000), ("40k", 40000),
    ("₹40,000", 40000), ("40,000 rs", 40000), ("budget 1.1 lakh", 110000), ("price 42000 kar do", 42000),
    ("bhada 38 hazar", 38000), ("40000 rupaye", 40000)])
def test_the_route_rate_is_read_however_it_is_written(text, rupees):
    assert find_money(text) == rupees


@pytest.mark.parametrize("text", ["need truck mumbai to delhi 12 ton 26/12/2026", "need truck mumbai to delhi 12000 kg",
                                  "call 9876543210", "12 ton", "need truck mumbai to delhi 12 ton 2026", "14 ton kar do"])
def test_no_rate_is_read_from_a_date_a_weight_or_a_phone(text):
    assert find_money(text) is None


def _opening(load):
    co, tid = build_deal(load, "+919811111111")
    return co, tid, co.outbox[0].text


@pytest.mark.parametrize("rate,start", [(40580, 38550), (40585, 38560), (40000, 38000), (12345, 11730), (9999, 9500)])
def test_the_call_starts_5_percent_below_the_rate_to_the_nearest_10(rate, start):
    from truckmatch.agents import opening_from_rate
    assert opening_from_rate(rate) == start


def test_the_call_opens_with_that_price():
    co, tid, line = _opening({**LOAD, "budget_inr": 40580})
    deal = next(iter(co.deals.values()))
    assert deal.threads[tid].offer == 38550 and deal.ceiling == 40580
    assert "अड़तीस हज़ार पाँच सौ पचास" in line and "चालीस हज़ार" not in line
    _, _, market = _opening(LOAD)                                    # no rate given: the market-based opening
    assert "अड़तीस हज़ार" not in market


def _talk(rate, *lines):
    """A call for a load with the user's rate: what the agent said after each owner line, and the deal."""
    co, tid, _ = _opening({**LOAD, "budget_inr": rate})
    said = []
    for t in lines:
        co.outbox = []
        co.carrier_reply(tid, t)
        said.append(" ".join(m.text for m in co.outbox))
    deal = next(iter(co.deals.values()))
    return said, deal, deal.threads[tid]


def test_a_bare_yes_is_asked_once_with_the_price_then_books():
    said, deal, _ = _talk(40000, "हाँ ठीक है")                         # may be someone near him: price said back
    assert said[0] == "अच्छा, फिर अड़तीस हज़ार रुपये में पक्का?" and deal.state != "booked"
    _, deal, _ = _talk(40000, "हाँ ठीक है", "हाँ")
    assert deal.state == "booked" and deal.price == 38000
    _, deal, _ = _talk(40000, "हाँ ठीक है", "नहीं")                     # no to the read-back: not booked
    assert deal.state != "booked"


def test_a_yes_with_the_price_books_at_once():
    _, deal, _ = _talk(40000, "हाँ अड़तीस हज़ार में चलेगा")
    assert deal.state == "booked" and deal.price == 38000


def test_a_no_asks_what_it_will_take():
    said, deal, th = _talk(40000, "नहीं")
    assert "कितने में करेंगे" in said[0] and deal.state != "booked" and th.state == "open"


def test_his_price_up_to_the_rate_is_taken():
    said, deal, _ = _talk(40000, "नहीं", "उनतालीस हज़ार लगेगा")
    assert deal.state == "booked" and deal.price == 39000


def test_above_the_rate_he_is_told_up_to_the_rate_not_more():
    said, deal, th = _talk(40000, "पचास हज़ार लगेगा")
    assert "चालीस हज़ार" in said[0] and "इससे ऊपर नहीं" in said[0] and th.offer == 40000 and deal.state != "booked"
    _, deal, _ = _talk(40000, "पचास हज़ार लगेगा", "ठीक है", "हाँ")       # then a yes (and the read-back): the rate
    assert deal.state == "booked" and deal.price == 40000


def test_still_more_or_no_after_the_rate_closes_politely():
    for last in ("पैंतालीस हज़ार से कम नहीं", "नहीं"):
        said, deal, th = _talk(40000, "पचास हज़ार लगेगा", last)
        assert th.state in ("rejected", "over_cap") and deal.state != "booked" and "फिर कभी कॉल" in said[1], last
        assert deal.ceiling == 40000 and th.offer == 40000                 # never above the rate


def test_no_without_a_figure_twice_closes():
    said, deal, th = _talk(40000, "नहीं", "नहीं भाई")
    assert th.state == "rejected" and "फिर कभी कॉल" in said[1]


def test_first_call_tells_payment_halting_and_labour_are_for_our_agent():
    from voice.agent.brain import TruckMatchBrain
    from voice.agent.trace import CallTrace
    co, tid = build_deal({**LOAD, "company": "Berger", "truck_size": "25 ton", "budget_inr": 40000}, "+919811111111")
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))
    said = []

    async def say(text, why=""):
        said.append(text)

    async def hang(reason):
        b.ending = True
    b._say, b._hang_up = say, hang
    b._drain_mine()

    async def run(lines):
        for t in lines:
            await b._on_owner(t)
    asyncio.run(run(["पेमेंट कब मिलेगा", "हाल्टिंग कितना मिलेगा", "हमाली कौन देगा"]))
    assert all("एजेंट कॉल करके बताएगा" in s for s in said), said
    assert not any(w in s for s in said for w in ("प्रतिशत", "पीओडी", "हॉल्टिंग मिलेगा", "रोलिंग रेडियस"))


def test_the_truck_right_line_has_no_payment():
    assert "पेमेंट" not in T["voice"]["truck_ok_tell"] and "पेमेंट" not in T["voice"]["truck_ok_tell_unknown"]


def test_the_owner_says_yes_twice_at_most():
    said, deal, _ = _talk(40000, "हाँ", "हाँ")                          # offer: yes; "...में पक्का?": yes -> booked
    assert deal.state == "booked" and len(said) == 2 and said[0] == "अच्छा, फिर अड़तीस हज़ार रुपये में पक्का?"
    said, deal, _ = _talk(40000, "हाँ", "उधर देखो कौन आया", "हाँ")      # unclear to the read-back: never asked a third time
    assert all("पक्का?" not in s for s in said[1:]) and deal.state == "booked"


LOW = ["ये कम है", "ये तो कम है", "इतने में तो नहीं चलेगा", "इतने में नहीं चलेगा", "itne me nahi chalega", "ye kam hai",
       "kam hai bhai", "रेट कम है", "थोड़ा बढ़ाओ", "थोड़ा और बढ़ा दो", "इतने में नहीं होगा", "इतने में नहीं जमेगा", "नहीं जमेगा",
       "इतने में कौन जाएगा", "बहुत कम है", "कुछ और बढ़ाओ तो देखते हैं", "नहीं पड़ता इतने में", "itne me nahi padta",
       "kuch badhao", "रेट थोड़ा कम लग रहा है", "इतने में गाड़ी नहीं जाएगी", "ना भाई इतने में नहीं", "इसमें तो घाटा है",
       "डीजल भी नहीं निकलेगा", "भाड़ा कम है", "bhada kam hai", "itne mein kaise hoga", "इतना कम में कौन करेगा"]


@pytest.mark.parametrize("text", LOW)
def test_the_price_is_too_low_is_never_a_yes_and_asks_his_price(text):
    from truckmatch.llm import classify_reply
    assert classify_reply(text)[0] in ("counter", "reject"), text
    said, deal, th = _talk(40000, text)
    assert "कितने में करेंगे" in said[0] and deal.state != "booked", (text, said)


@pytest.mark.parametrize("text", ["चलेगा", "हाँ चलेगा", "इतने में चलेगा", "ठीक है इतने में कर देंगे", "हाँ ठीक है"])
def test_real_yeses_are_still_yes(text):
    from truckmatch.llm import classify_reply
    assert classify_reply(text)[0] == "accept", text
