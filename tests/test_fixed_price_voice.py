"""On phone calls the price is fixed: the agent never raises it (truckmatch/agents.py FIXED_PRICE_VOICE)."""
from voice.agent.bot import demo_deal


def _talk(lines):
    co, tid = demo_deal("+919800000002")
    deal = co.deals["L1"]
    start = deal.threads[tid].offer
    co.outbox = []
    said = []
    for t in lines:
        co.carrier_reply(tid, t)
        said += [m.text for m in co.outbox if m.role == "carrier"]
        co.outbox = []
    return co, deal, deal.threads[tid], start, said


def test_owner_asks_more_price_stays():
    co, deal, th, start, said = _talk(["सत्तर हज़ार लगेगा", "अस्सी हज़ार"])
    assert th.offer == start and th.state == "open"
    assert "फ़िक्स" in said[0] and "फ़ाइनल" in said[1]


def test_owner_asks_more_three_times_closes():
    co, deal, th, start, said = _talk(["सत्तर हज़ार लगेगा", "अस्सी हज़ार", "पचहत्तर हज़ार"])
    assert th.offer == start and th.state != "open" and deal.state != "booked"
    assert "फिर कभी कॉल" in said[-1]


def test_no_closes_politely():
    co, deal, th, start, said = _talk(["नहीं"])
    assert th.state != "open" and "फिर कभी कॉल" in said[-1]


def test_ok_after_hold_books_at_fixed_price():
    co, deal, th, start, said = _talk(["सत्तर हज़ार लगेगा", "ठीक है", "हाँ"])
    assert deal.state == "booked" and deal.price == start               # a yes after "the rate is fixed", read back
    assert "फ़िक्स" in said[0] and said[1].endswith("में पक्का?") and len(said) == 3
    assert "एजेंट आपको कॉल करके कन्फ़र्म करेगा" in said[2]
