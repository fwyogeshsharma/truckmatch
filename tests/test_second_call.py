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


def test_berger_terms_are_read_in_parts_before_the_final_yes():
    co, tid = build_deal(LOAD, "+919811111111", "Ramesh", stage="book")
    groups = companies.second_call_groups("Berger")
    assert len(groups) == 6 and co.second_call == {"company": "Berger", "groups": groups}
    lines = [m.text for m in co.outbox]
    assert len(lines) == 2 and "Berger" not in lines[0] and "पुणे से चेन्नई" in lines[0]
    assert lines[1].startswith(groups[0]) and lines[1].endswith("ठीक है?")
    assert all(m.to == "+919811111111" and m.role == "carrier" for m in co.outbox)
    assert "₹" not in "".join(lines) and "रुपये" in groups[0]
    text = "".join(groups)
    for must in ("तीन सौ", "दो सौ पचहत्तर", "पच्चीस", "दो सौ पचास", "सेफ़्टी शूज़", "पाँच सौ", "अस्सी प्रतिशत", "बारह सौ", "पाँच हज़ार", "स्टॉपर", "डिजिलॉकर"):
        assert must in text, must


def test_the_terms_that_are_unclear_in_the_brief_are_not_spoken():
    said = "".join(companies.second_call_groups("Berger"))
    assert "वापसी पर हर प्लाईवुड के दो सौ रुपये मालिक को मिलेंगे" in said and "बाक़ी जानकारी हमारा एजेंट बताएगा" in said  # confirmed
    assert "डाला" not in said or "कौन देगा" not in said                               # who pays the ₹500 daala: still not said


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
    for must in ("## Second call", "book <number>", "₹300", "₹25", "₹275", "₹250 each", "₹500 daala", "80% after loading", "₹1200",
                 "₹5000", "stopper", "300 rs givein by the truck driver", "tirpal 5000 penelty", "### Second call: to confirm",
                 "₹200 per plywood goes to the owner", "Who pays the ₹500 daala"):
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
    assert companies.second_call_groups("Bajrang Wire") == []                      # no terms yet: only the final yes
    companies.sync_standing("Raydean")
    text = companies.md_path("Raydean").read_text(encoding="utf-8")
    assert "## Second call" in text and "Loading and unloading can take 2 to 4 days." in text
