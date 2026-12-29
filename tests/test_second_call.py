"""The second call: "book <number>" in the chat. The company's terms are read in parts, then a final yes books it."""
import asyncio
from datetime import date

import pytest

from truckmatch import api, companies
from truckmatch.calls import CallQueue, book_command_of, build_deal, call_numbers, command_of

LOAD = dict(load_id="LB2", shipper_id="S1", shipper_name="Ravi", phone="+919800000001", origin="pune",
            destination="chennai", weight_tonnes=12, truck_type="open_body", pickup_date="2026-12-30", material="paint and putty",
            company="Berger")


def test_book_is_its_own_command_and_call_is_unchanged():
    assert book_command_of("book 9876543210") == "one" and book_command_of("Book 9876543210, 9123456780") == "one"
    assert book_command_of("book all") == "all" and book_command_of("book above") == "all"
    assert command_of("book 9876543210") is None                      # not a first call
    assert book_command_of("call 9876543210") is None and command_of("call 9876543210") == "one"
    assert book_command_of("book a truck") is None and book_command_of("booking done") is None
    assert call_numbers("book 9876543210, 9123456780") == (["+919876543210", "+919123456780"], [])


def test_a_booking_call_and_a_first_call_for_the_same_number_are_both_kept():
    q = CallQueue()
    q.put([{"number": "+919876543210", "load": LOAD, "stage": "call"}], requester="u")
    q.put([{"number": "+919876543210", "load": LOAD, "stage": "book"}], requester="u")
    q.put([{"number": "+919876543210", "load": LOAD, "stage": "book"}], requester="u")       # twice: once
    assert len(q) == 2 and q.take()["stage"] == "call" and q.take()["stage"] == "book"


def test_a_booked_first_call_does_not_cancel_the_waiting_booking_calls():
    q = CallQueue()
    q.put([{"number": "+919876543210", "load": LOAD, "stage": "call"},
           {"number": "+919123456780", "load": LOAD, "stage": "book"}], requester="u")
    q.take()
    assert q.finished(booked=True) == 0 and len(q) == 1


def test_the_call_first_says_how_many_terms_and_asks_if_the_owner_wants_to_listen():
    co, tid = build_deal(LOAD, "+919811111111", "Ramesh", stage="book")
    groups, asks = companies.second_call_groups("Berger"), companies.second_call_asks("Berger")
    assert len(groups) == 6 and co.second_call["groups"] == groups and co.second_call["asks"] == asks
    lines = [m.text for m in co.outbox]
    assert len(lines) == 1 and "Berger" not in lines[0] and "पुणे से चेन्नई" in lines[0]
    assert "छह शर्तें और सावधानियाँ" in lines[0] and "सुनना चाहेंगे" in lines[0]
    assert all(m.to == "+919811111111" and m.role == "carrier" for m in co.outbox)
    assert "₹" not in lines[0] and "रुपये" not in lines[0]


def test_no_payment_and_no_amount_is_said_while_the_terms_are_read():
    said = "".join(companies.second_call_groups("Berger"))
    for no in ("रुपये", "₹", "प्रतिशत", "पेमेंट", "तीन सौ", "सौ ", "हज़ार", "पाँच सौ", "बारह सौ"):
        assert no not in said, no
    for must in ("मुंशियाना", "सेफ़्टी शूज़", "डाला चार्ज", "डिजिलॉकर", "नशा", "हॉल्टिंग चार्ज", "स्टॉपर", "तिरपाल", "पेनल्टी"):
        assert must in said, must
    asks = "".join(companies.second_call_asks("Berger"))                       # said only if the owner asks
    for must in ("तीन सौ", "दो सौ पचहत्तर", "दो सौ पचास", "सौ रुपये के", "पाँच सौ", "बारह सौ", "पाँच हज़ार", "मालिक को मिलेंगे"):
        assert must in asks, must
    pay = companies.second_call_payment("Berger")
    assert "अस्सी प्रतिशत लोडिंग के बाद" in pay and "बीस प्रतिशत पीओडी मिलने के बाद" in pay
    assert "प्रतिशत" not in "".join(companies.second_call_groups("Raydean"))


def test_a_company_without_terms_only_asks_for_the_final_yes():
    for company in ("Bajrang Wire", "Acme", ""):
        co, _ = build_deal({**LOAD, "company": company}, "+919811111111", stage="book")
        assert co.second_call["groups"] == [] and len(co.outbox) == 1
        assert co.outbox[0].text.endswith("बुकिंग पक्की कर दें? हाँ या नहीं बोलिए।")


def test_the_first_call_is_unchanged():
    co, _ = build_deal(LOAD, "+919811111111")
    assert not hasattr(co, "second_call") and co.outbox and "शर्तें" not in co.outbox[0].text


def test_the_md_has_the_second_call_terms_the_brief_and_what_to_confirm():
    text = companies.ensure_md("Berger").read_text(encoding="utf-8")
    for must in ("## Second call", "book <number>", "munshiyana", "₹300", "₹25", "₹275", "₹250 each", "daala charge", "80% after loading",
                 "₹1200", "₹5000", "stopper", "300 rs givein by the truck driver", "tirpal 5000 penelty", "### Second call: to confirm",
                 "₹200 per plywood goes to the owner", "Who pays the ₹500 daala", "wants to listen"):
        assert must in text, must
    assert "## Load requirements log" in text
    assert "## Second call" not in companies.ensure_md("Bajrang Wire").read_text(encoding="utf-8")


def test_the_result_of_a_booking_call_is_told_without_a_price(monkeypatch):
    said = []

    async def tell(phone, text, chat=""):
        said.append(text)
    monkeypatch.setattr(api, "_tell", tell)
    monkeypatch.setattr(api, "call_queue", CallQueue())
    asyncio.run(api.call_result(api.CallResult(number="+919811111111", result="terms accepted: booking confirmed", booked=True)))
    asyncio.run(api.call_result(api.CallResult(number="+919811111111", result="x", booked=True, price=32000)))
    assert said[0].startswith("+919811111111 accepted the terms: booking confirmed.") and "₹" not in said[0]
    assert "accepted at ₹32,000" in said[1]


def test_raydean_second_call_tells_the_owner_loading_and_unloading_can_take_2_to_4_days():
    groups = companies.second_call_groups("Raydean")
    assert len(groups) == 1 and "दो से चार दिन" in groups[0]
    co, _ = build_deal({**LOAD, "company": "Raydean"}, "+919811111111", stage="book")
    assert "एक शर्त है" in co.outbox[0].text and "सुनना चाहेंगे" in co.outbox[0].text
    assert companies.second_call_groups("Bajrang Wire") == []                      # no terms yet: only the final yes
    companies.sync_standing("Raydean")
    text = companies.md_path("Raydean").read_text(encoding="utf-8")
    assert "## Second call" in text and "Loading and unloading can take 2 to 4 days." in text


def test_an_amount_asked_on_the_second_call_sends_the_owner_to_our_agent():
    """No rate is said on a call: the owner has our agent's number from the first round, so he is asked to call him."""
    from voice.agent.brain import TruckMatchBrain
    from voice.agent.trace import CallTrace
    from truckmatch.llm import T
    co, tid = build_deal(LOAD, "+919811111111", stage="book")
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
    asyncio.run(run(["हाँ सुनाइए", "मुंशियाना कितना देना होगा", "प्लाईवुड कितने का है", "कितने दिन लगेंगे"]))
    assert said[1] == said[2] == T["voice"]["book_rate_agent"] and "दोबारा कॉल" in said[1]
    assert all("रुपये" not in s and "सौ" not in s for s in said)
    assert said[3] != T["voice"]["book_rate_agent"]                     # a time, not an amount
    assert "दोबारा कॉल" in T["voice"]["book_tell"]



def _second(lines):
    from voice.agent.brain import TruckMatchBrain
    from voice.agent.trace import CallTrace
    co, tid = build_deal(LOAD, "+919811111111", stage="book")
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))
    said, why = [], []

    async def say(text, w=""):
        said.append(text)
        why.append(w)

    async def hang(reason):
        b.ending = True
    b._say, b._hang_up = say, hang
    b._drain_mine()

    async def run():
        for t in lines:
            await b._on_owner(t)
    asyncio.run(run())
    return b, said, why


def test_the_terms_are_skipped_only_on_a_short_clear_no():
    """People talking near the owner ("... पता नहीं भाई ...") must not make the agent skip every term."""
    from truckmatch.llm import T
    b, said, why = _second(["हाँ सुनाइए आज बहुत गर्मी है ड्राइवर को फ़ोन करो पता नहीं कहाँ रह गया"])
    assert said[-1] == T["voice"]["book_listen_again"] and b.part < 0 and not b.accepted
    b, said, why = _second(["पता नहीं"])
    assert said[-1] == T["voice"]["book_listen_again"]
    b, said, why = _second(["नहीं, सीधे बुक करो"])                    # a clear no: straight to the final yes
    assert said[-1] == T["voice"]["book_skip"]


def test_the_second_call_starts_with_route_date_and_booking_being_confirmed_no_price():
    from datetime import date
    from truckmatch.schemas import Load
    for comp, size, n in (("Berger", "25 ton", "छह शर्तें"), ("Raydean", "20 feet", "एक शर्त"), ("Bajrang Wire", "25 ton", "")):
        L = Load("L1", "S1", "Ravi", "+919999000111", "lucknow", "kanpur", 12, "open_body", date(2026, 12, 30),
                 material="paint", company=comp, truck_size=size, budget_inr=40580)
        d = L.to_dict()
        d["pickup_date"] = L.pickup_date.isoformat()
        co, tid = build_deal(d, "+919811111111", stage="book")
        first = co.outbox[0].text
        assert "लखनऊ से कानपुर, तीस दिसंबर की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो रही है" in first, first
        assert "रुपये" not in first and "हज़ार" not in first                 # no price on the second call
        assert (n in first) if n else "बुकिंग पक्की कर दें?" in first         # each company's own terms
