from datetime import date, timedelta

import pandas as pd
from fastapi.testclient import TestClient

from truckmatch.agents import Coordinator
from truckmatch.geo import normalise_city, road_km
from truckmatch.ingest import parse_message, parse_weight, normalise_truck_type, df_to_loads, df_to_trucks
from truckmatch.llm import classify_reply
from truckmatch.matcher import Matcher
from truckmatch.schemas import Load, Truck

REF = date(2026, 12, 11)


def test_city_aliases_and_distance():
    assert normalise_city("Bhiwandi (MH)") == "mumbai"
    assert normalise_city("BLR") == "bengaluru"
    assert 1300 < road_km("Mumbai", "Delhi") < 1700


def test_weights_and_types():
    assert parse_weight("18000 kg") == 18.0
    assert parse_weight("18 MT") == 18.0
    assert normalise_truck_type("32ft SXL") == "container"
    assert normalise_truck_type("14 wheeler open") == "open_body"


def test_messy_columns():
    df = pd.DataFrame([{"Loading Point": "Pune", "Unloading Point": "Chennai", "Wt": "12 ton",
                        "Vehicle Type": "32 ft MXL", "Loading Date": "12/12/2026", "Party": "Apex"}])
    loads, issues = df_to_loads(df, ref=REF)
    assert not issues and loads[0].origin == "pune" and loads[0].truck_type == "container"


def test_whatsapp_messages():
    k, t, _ = parse_message("Gaadi khali MH 04 KL 7781 32ft SXL at Bhiwandi, return Delhi side", "Sanjay", REF)
    assert k == "truck" and t.current_city == "mumbai" and "delhi" in t.preferred_destinations
    k, l, _ = parse_message("Need truck Morbi to Hyderabad 24 ton tiles, open body, 14 Dec", "Om", REF)
    assert k == "load" and l.origin == "morbi" and l.pickup_date == date(2026, 12, 14)


def test_reply_understanding():
    assert classify_reply("ok chalega")[0] == "accept"
    assert classify_reply("85k lagega") == ("counter", 85000)
    assert classify_reply("kam se kam 90 hazar")[0] == "counter"
    assert classify_reply("nahi bhai busy hai")[0] == "reject"
    assert classify_reply("book karo 90k")[0] == "counter"   # 'book' must not read as 'ok'


def test_hindi_reply_phrases():
    """Every phrase in tests/data/reply_phrases.csv (typed, Roman and Devanagari speech) is understood."""
    import csv
    from pathlib import Path
    with open(Path(__file__).parent / "data" / "reply_phrases.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            want = (r["intent"], float(r["amount"]) if r["amount"] else None)
            assert classify_reply(r["text"]) == want, f"#{r['id']} {r['text']!r}"


def _pair():
    load = Load("L1", "S1", "Apex", "+919800000001", "pune", "chennai", 12, "container", REF)
    truck = Truck("T1", "O1", "Ramesh Yadav", "+919800000002", "MH12AB1234", "container", 15, "pune", REF,
                  ["chennai"], rating=4.5, trips_completed=30, kyc_verified=True)
    return load, truck


def test_infeasible_type_rejected():
    load, truck = _pair()
    truck.truck_type = "tanker"
    assert Matcher().score(load, truck) is None


def test_negotiation_books_within_ceiling():
    load, truck = _pair()
    co = Coordinator()
    co.add_trucks([truck])
    deal = co.post_load(load)
    co.shipper_reply("L1", "ok")
    first_offer = deal.threads["T1"].offer
    co.carrier_reply("T1", f"{int(first_offer * 1.08)} lagega")
    assert deal.state == "searching" and deal.threads["T1"].offer > first_offer
    co.carrier_reply("T1", "ok")
    assert deal.state == "searching" and deal.threads["T1"].pending   # read-back "₹X pakka?" first
    co.carrier_reply("T1", "haan pakka")
    assert deal.state == "booked" and deal.price <= deal.ceiling


def _searching():
    load, truck = _pair()
    co = Coordinator()
    co.add_trucks([truck])
    deal = co.post_load(load)
    co.shipper_reply("L1", "ok")
    return co, deal, deal.threads["T1"]


def test_readback_no_does_not_book():
    """W2: a misheard lower figure is read back; 'nahi' keeps negotiating instead of booking it."""
    co, deal, th = _searching()
    offer = th.offer
    co.carrier_reply("T1", f"haan {int(offer * 0.7)} chalega")
    assert deal.state == "searching" and th.pending == int(offer * 0.7)
    co.carrier_reply("T1", "nahi nahi")
    assert deal.state == "searching" and th.pending is None and th.state == "open"
    co.carrier_reply("T1", "theek hai")
    co.carrier_reply("T1", "haan")
    assert deal.state == "booked" and deal.price == offer


def test_readback_unclear_never_books():
    co, deal, th = _searching()
    co.carrier_reply("T1", "ok")
    for _ in range(4):
        co.carrier_reply("T1", "haan bataiye")
    assert deal.state == "searching"


def test_shipper_ok_cannot_ratchet_price():
    """W1: one approval per owner; asks far above the market band are never put to the shipper."""
    co, deal, th = _searching()
    high = deal.band[2]
    for _ in range(4):                                # owner holds out above the ceiling
        co.carrier_reply("T1", f"{int(high * 1.2)} lagega")
    assert deal.state == "need_approval"
    co.shipper_reply("L1", "ok")                      # shipper approves 1.2x once
    co.carrier_reply("T1", f"{int(high * 1.9)} lagega")   # owner raises again
    assert deal.state != "need_approval" or co._best_over_cap(deal) is None
    co.shipper_reply("L1", "haan")
    assert deal.state != "booked"


def test_far_above_band_not_offered_to_shipper():
    co, deal, th = _searching()
    for _ in range(4):
        co.carrier_reply("T1", f"{int(deal.band[2] * 5)} lagega")
    assert deal.state == "no_trucks"


def test_critical_reply_findings():
    """U1-U8 from docs/review-findings.md."""
    from truckmatch.llm import classify_reply as c
    expect = {
        "not ok": "reject", "not okay bhai": "reject",                                   # U1
        "haan bataiye": "unclear", "हां बताइए": "unclear", "हांजी बोलिये": "unclear",       # U2
        "haanji namaste": "unclear", "haan sun raha hoon": "unclear", "haan ek second": "unclear",
        "ha ha ha": "unclear",
        "theek hai sochta hoon": "unclear", "ok I will think": "unclear",                 # U3
        "ok call you later": "unclear",
        "chalega kya?": "unclear",                                                         # U4
        "haan haan 45 mein toh kabhi nahi": "counter",                                     # U5
        "45 ok but advance 30": "unclear", "ok 45, 25000 advance": "unclear",               # U6
        "theek hai par advance 40 chahiye": "unclear", "haan ji, 80% advance": "unclear",
        "40 se 45 ke beech": "unclear", "50 ya 45, jo theek lage": "unclear",              # U7
        "theek hai na": "accept",
    }
    for text, intent in expect.items():
        assert c(text)[0] == intent, (text, c(text))
    assert c("50 mein chalega kya?") == ("counter", 50000)                                 # U4
    assert c("haan haan 45 mein toh kabhi nahi")[1] is None                                # U5
    assert c("44 5 hundred ok") == ("accept", 44500)                                       # U8
    assert c("48 500") == ("counter", 48500)
    assert c("47 aur 500") == ("counter", 47500)
    assert c("पचपन हज़ार रुपये से कम नहीं होगा") == ("counter", 55000)


def test_walked_away_owner_is_not_booked():
    load, truck = _pair()
    co = Coordinator()
    co.add_trucks([truck])
    deal = co.post_load(load)
    co.shipper_reply("L1", "ok")
    co.carrier_reply("T1", "500000 lagega")
    co.carrier_reply("T1", "nahi, busy")
    assert deal.state == "no_trucks"


def test_api_message_flow():
    from truckmatch import api
    c = TestClient(api.app)
    r = c.post("/message", json={"phone": "9820011223", "name": "Sanjay",
                                 "text": "Gaadi khali MH 04 KL 7781 32ft SXL at Pune today, return Chennai"})
    assert r.json()["understood"]
    r = c.post("/message", json={"phone": "9822033445", "name": "Apex",
                                 "text": "Need truck Pune to Chennai 12 ton auto parts 32ft container today"})
    assert any(m["role"] == "shipper" for m in r.json()["sent"])
    assert c.get("/deals").json()[0]["state"] == "quoted"


def test_amount_to_hindi_words_round_trip():
    """Prices spoken by the agent (TTS) must read back to the same number."""
    from truckmatch.hindi import amount_to_hindi_words, ask_amount
    assert amount_to_hindi_words(48500) == "अड़तालीस हज़ार पाँच सौ रुपये"
    for x in list(range(1000, 200000, 250)) + [49750, 125000, 150000, 999999]:
        assert ask_amount(amount_to_hindi_words(x))[0] == x, x


def test_plain_no_asks_for_rate_before_closing():
    """'नहीं…' cut short is often 'नहीं, इतने में नहीं होगा': ask the owner's rate once, then negotiate."""
    co, deal, th = _searching()
    co.carrier_reply("T1", "नहीं")
    assert th.state == "open" and th.asked_rate and "rate" in co.outbox[-1].text.lower()
    co.carrier_reply("T1", f"{int(th.offer * 1.1)} lagega")
    assert th.state == "open" and th.last_ask


def test_second_no_closes():
    co, deal, th = _searching()
    co.carrier_reply("T1", "nahi")
    co.carrier_reply("T1", "nahi bhai")
    assert th.state == "rejected"


def test_walkaway_closes_at_once():
    co, deal, th = _searching()
    co.carrier_reply("T1", "गाड़ी खाली नहीं है")
    assert th.state == "rejected" and not th.asked_rate


def test_sounds_unfinished():
    """Turn-taking: wait a little longer when the owner stops mid-number or mid-thought."""
    from truckmatch.hindi import sounds_unfinished as u
    for t in ["अड़तालीस", "पचास", "एक लाख", "देखो भाई", "सैंतालीस", "48", "adtalis", "ek lakh", "pachas aur",
              "theek hai lekin", "sadhe"]:
        assert u(t), t
    for t in ["हाँ", "नहीं", "हाँ पक्का", "ठीक है", "पचपन हज़ार", "थोड़ा और बढ़ा दो", "उनसठ हज़ार नौ सौ",
              "डेढ़ लाख", "सवा लाख", "dedh lakh", "kar do", "48000", "हाँ ठीक है", "रुको"]:
        assert not u(t), t


def test_goods_found_anywhere_in_the_posting():
    from truckmatch.ingest import find_material
    want = {"delhi to meerut 12 ton paint": "paint", "need truck delhi to meerut 12 ton steel tomorrow": "steel",
            "need truck x to y 12 ton material: furniture": "furniture", "12 ton maal furniture": "furniture",
            "delhi se meerut 12 ton paint ka maal hai": "paint", "material paint kal": "paint",
            "12 ton goods auto parts open body": "auto parts", "need truck delhi to meerut 12 ton": "general"}
    assert {t: find_material(t) for t in want} == want


def _chat(monkeypatch):
    """The app chat (WebSocket handler) for one load provider; returns say(text) -> what the chat showed."""
    import asyncio
    from truckmatch import api
    told = []

    async def send_to(phone, msg):                                  # what _tell pushes to the chat window
        told.append(msg.get("text") or f"<{msg['type']}>")
    monkeypatch.setattr(api.manager, "send_to", send_to)
    monkeypatch.setattr(api.co, "deals", {})
    monkeypatch.setattr(api, "_pending", {})
    monkeypatch.setattr(api, "_draft", {})
    monkeypatch.setattr(api, "_chat_load", {})
    monkeypatch.setattr(api, "_load_chat", {})
    monkeypatch.setattr(api, "company_choices", lambda phone: [])   # chat tests: no company (tests/test_company.py covers them)
    api.call_queue.clear()

    def say(text, chat="main"):
        told.clear()
        r = asyncio.run(api._handle_text_ws("9822033445", text, "Apex", chat))
        return told + r.get("problems", [])
    return api, say


def test_left_out_details_use_defaults_and_remind(monkeypatch):
    api, say = _chat(monkeypatch)
    shown = say("need truck delhi to meerut 12 ton maal")
    L = next(iter(api.co.deals.values())).load
    assert (L.truck_type, L.material) == ("open_body", "general")              # posted with the defaults
    assert any("Not given: truck type (open body" in t and "loading date (today" in t and "goods (" in t for t in shown)
    shown = say("call 9876543210")                                             # asked before calling, not called
    assert len(api.call_queue) == 0 and any(t.startswith("Before calling:") for t in shown)
    shown = say("container kal paint")                                         # details added: load updated, call goes
    L = next(iter(api.co.deals.values())).load
    assert (L.truck_type, L.material) == ("container", "paint") and L.pickup_date > date.today()
    assert len(api.call_queue) == 1 and api.call_queue.take()["load"]["material"] == "paint"


def test_ok_goes_ahead_with_the_defaults(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint")
    say("call 9876543210")
    shown = say("ok go ahead")
    assert any(t.startswith("OK, going ahead: truck type (open body") for t in shown)
    item = api.call_queue.take()
    assert item["load"]["truck_type"] == "open_body" and item["load"]["material"] == "paint"


def test_full_posting_has_no_reminder_and_route_weight_still_required(monkeypatch):
    api, say = _chat(monkeypatch)
    shown = say("need truck delhi to meerut 12 ton paint open body tomorrow")
    assert not any("Not given" in t for t in shown) and not api._pending
    shown = say("need truck delhi to meerut")
    assert any("How many tons of material do you have?" in t for t in shown) and len(api.co.deals) == 1    # kept until the weight comes


def test_posting_sent_in_parts_is_joined(monkeypatch):
    api, say = _chat(monkeypatch)
    shown = say("mumbai to delhi")
    assert any("'need truck mumbai to delhi'" in t and "How many tons of material do you have?" in t for t in shown) and not api.co.deals
    say("10 ton 26/12/2026")                                                    # the parts make one load
    L = next(iter(api.co.deals.values())).load
    assert (L.origin, L.destination, L.weight_tonnes) == ("mumbai", "delhi", 10)
    assert (L.pickup_date.day, L.pickup_date.month, L.pickup_date.year) == (26, 12, 2026)
    assert not api._draft


def test_route_and_weight_without_need_truck_words_is_a_load(monkeypatch):
    api, say = _chat(monkeypatch)
    say("mumbai to delhi 10 ton")
    L = next(iter(api.co.deals.values())).load
    assert (L.origin, L.destination, L.weight_tonnes) == ("mumbai", "delhi", 10)


def test_asking_for_numbers_before_a_load_says_what_is_missing(monkeypatch):
    api, say = _chat(monkeypatch)
    assert any(t.startswith("No load posted yet") for t in say("truck owners numbers ?"))
    say("mumbai to delhi")
    shown = say("truck owners numbers ?")
    assert any("not posted yet" in t and "How many tons of material do you have?" in t for t in shown)


def test_asking_for_numbers_after_a_load_shows_the_list_again(monkeypatch):
    api, say = _chat(monkeypatch)
    first = say("need truck mumbai to delhi 12 ton paint")
    lists = [t for t in first if "Ph:" in t]
    if lists:                                                                   # only when no app truck fits
        assert say("truck owners numbers ?")[-1] == lists[-1]


def test_small_talk_never_says_a_load_was_saved(monkeypatch):
    from truckmatch import chat_answer

    class LLM:
        online = True
        def small_talk(self, text, past):
            return "Hello! Your Mumbai to Delhi load is 10 tonnes scheduled for 26 Dec 2026."
    class Co:
        llm = LLM()
    reply = chat_answer.small_talk(Co(), "9822033445", "10 ton 26/12/2026")
    assert "scheduled" not in reply and "26 Dec" not in reply


def test_any_detail_can_change_after_posting(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow")
    shown = say("make it 14 ton")
    L = next(iter(api.co.deals.values())).load
    assert L.weight_tonnes == 14 and any(t.startswith("Updated: 14 t") for t in shown)
    say("kal nahi parso")
    assert next(iter(api.co.deals.values())).load.pickup_date == date.today() + timedelta(days=2)
    say("change route to delhi to agra")
    L = next(iter(api.co.deals.values())).load
    assert (L.origin, L.destination, L.weight_tonnes, L.material) == ("delhi", "agra", 14, "paint")
    assert len(api.co.deals) == 1                                               # the same load, changed


def test_a_later_part_replaces_the_earlier_one(monkeypatch):
    api, say = _chat(monkeypatch)
    say("mumbai to delhi")
    say("no wait")                                                              # not a part: kept as it was
    say("10 ton 26/12/2026")
    assert next(iter(api.co.deals.values())).load.weight_tonnes == 10


def test_price_question_gives_the_market_rate(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow")
    low, _, high = next(iter(api.co.deals.values())).band
    shown = say("kitna lagega?")
    assert any(f"₹{low:,.0f}" in t and f"₹{high:,.0f}" in t for t in shown)


def test_chat_continues_after_a_restart(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow")
    say("mumbai to delhi")                                                      # a second posting, half typed
    first = next(iter(api.co.deals.values())).load.load_id
    monkeypatch.setattr(api.co, "deals", {})                                    # the backend restarts
    monkeypatch.setattr(api, "_draft", {})
    monkeypatch.setattr(api, "_pending", {})
    assert api.restore() == 1 and first in api.co.deals and api._draft
    say("10 ton")                                                               # the half-typed one goes on
    L = list(api.co.deals.values())[-1].load
    assert (L.origin, L.destination, L.weight_tonnes) == ("mumbai", "delhi", 10)
    say("make it 15 ton")                                                       # and can still change
    assert list(api.co.deals.values())[-1].load.weight_tonnes == 15


def test_every_chat_line_is_written_down(monkeypatch):
    import json
    from truckmatch import chat_record
    api, say = _chat(monkeypatch)
    say("mumbai to delhi")
    lines = chat_record.read_lines("+919822033445", "main")
    assert lines[0]["who"] == "user" and lines[0]["text"] == "mumbai to delhi"
    assert lines[1]["who"] == "system" and "How many tons of material do you have?" in lines[1]["text"]


def test_step_by_step_questions(monkeypatch):
    api, say = _chat(monkeypatch)
    assert say("need truck", "c1")[-1].startswith("Step 1/6: Where from?")
    assert say("Mumbai", "c1")[-1].startswith("Step 2/6: Where to?")
    assert say("delhi tak", "c1")[-1].startswith("Step 3/6: How many tons of material do you have?")
    assert say("10", "c1")[-1].startswith("Step 4/6: Truck type?")
    assert say("something odd", "c1")[-1].startswith("Sorry, I did not get that. Truck type?")
    assert say("container", "c1")[-1].startswith("Step 5/6: Loading date?")
    assert say("skip", "c1")[-1].startswith("Step 6/6: What goods?")
    assert not api.co.deals
    shown = say("paint", "c1")                                                  # the last answer posts the load
    L = next(iter(api.co.deals.values())).load
    assert (L.origin, L.destination, L.weight_tonnes, L.truck_type, L.material, L.pickup_date) == (
        "mumbai", "delhi", 10, "container", "paint", date.today())
    assert not any("Not given" in t for t in shown)                             # skipped on purpose: no reminder


def test_step_by_step_takes_a_whole_sentence_too(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck", "c1")
    assert say("mumbai to delhi 12 ton", "c1")[-1].startswith("Step 4/6")       # route and tons in one go
    say("skip", "c1"); say("kal", "c1"); say("skip", "c1")
    L = next(iter(api.co.deals.values())).load
    assert (L.origin, L.weight_tonnes, L.truck_type) == ("mumbai", 12, "open_body")


def test_each_chat_has_its_own_load(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say("need truck mumbai to pune 8 ton container tomorrow steel", "b")
    assert len(api.co.deals) == 2
    say("make it 14 ton", "a")                                                  # changes chat a's load only
    by_route = {d.load.destination: d.load for d in api.co.deals.values()}
    assert by_route["meerut"].weight_tonnes == 14 and by_route["pune"].weight_tonnes == 8
    assert "Meerut" in " ".join(say("kitne ton ka hai?", "a")) and "Pune" in " ".join(say("kitne ton ka hai?", "b"))
    shown = say("need truck lucknow to kanpur 5 ton", "a")                      # a second load in chat a: refused
    assert any("Tap + New chat" in t for t in shown) and len(api.co.deals) == 2


def test_calls_use_the_chats_own_list(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say("call 9876543210", "a")
    assert api.call_queue.take()["load"]["destination"] == "meerut"
    shown = say("call all", "b")                                                # chat b has no list
    assert any("in this chat yet" in t for t in shown)


def test_form_posts_a_load(monkeypatch):
    import asyncio
    api, say = _chat(monkeypatch)
    form = {"from": "Delhi", "to": "Meerut", "weight": "12", "truck_type": "container", "date": "2026-12-30",
            "goods": "Paint", "budget": "", "notes": "fragile"}
    r = asyncio.run(api._handle_form_ws("9822033445", form, "Apex", "f1"))
    L = next(iter(api.co.deals.values())).load
    assert r["understood"] and (L.origin, L.destination, L.weight_tonnes, L.truck_type, L.material, L.notes) == (
        "delhi", "meerut", 12, "container", "paint", "fragile")
    assert L.pickup_date == date(2026, 12, 30) and not api._pending
    bad = asyncio.run(api._handle_form_ws("9822033445", {"from": "Delhi", "to": "", "weight": "0"}, "Apex", "f2"))
    assert not bad["understood"] and any("cities" in p for p in bad["problems"])


def test_repeat_a_past_load(monkeypatch):
    import asyncio
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint container tomorrow", "a")
    first = next(iter(api.co.deals.values())).load
    shown = say("repeat parso", "b")                                            # typed in a new chat
    L = api.co.deals[api._chat_load[api._ck("+919822033445", "b")]].load
    assert L.load_id != first.load_id and (L.origin, L.destination, L.weight_tonnes, L.truck_type, L.material) == (
        "delhi", "meerut", 12, "container", "paint")
    assert L.pickup_date == date.today() + timedelta(days=2) and any(t.startswith("Repeated:") for t in shown)
    asyncio.run(api._handle_repeat_ws("9822033445", first.load_id, "c"))       # the Repeat button
    assert len(api.co.deals) == 3


def test_chats_come_back_after_a_restart(monkeypatch):
    from truckmatch import chat_record
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say("need truck", "b"); say("pune", "b")                                    # chat b: half way through the steps
    for name in ("deals",):
        monkeypatch.setattr(api.co, name, {})
    for name in ("_draft", "_pending", "_chat_load", "_load_chat"):
        monkeypatch.setattr(api, name, {})
    assert api.restore() == 1
    assert say("agra", "b")[-1].startswith("Step 3/6")                          # chat b goes on where it stopped
    say("make it 14 ton", "a")
    assert next(d for d in api.co.deals.values() if d.load.destination == "meerut").load.weight_tonnes == 14
    titles = {c["chat"]: c["title"] for c in api._chat_list("+919822033445")}
    assert titles["a"].startswith("Delhi → Meerut") and "pune" in titles["b"]
    assert chat_record.read_lines("+919822033445", "b")[0]["text"] == "need truck"


def test_typed_words_open_the_form(monkeypatch):
    api, say = _chat(monkeypatch)
    for t in ("form", "give form", "Give me the form", "form do", "form bhejo", "form chahiye", "open form please"):
        assert "<open_form>" in say(t, "x"), t
    assert not api.co.deals and "<open_form>" not in say("form ka matlab kya hai?", "x")
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "y")
    shown = say("give form", "y")                                               # this chat has its load already
    assert "<open_form>" not in shown and any("Tap + New chat to fill a form" in t for t in shown)


def test_clear_keeps_the_load_and_delete_removes_it(monkeypatch):
    from truckmatch import chat_record
    api, say = _chat(monkeypatch)
    phone = "+919822033445"
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say("call 9876543210", "a")
    say("need truck", "b"); say("pune", "b")
    api.clear_chat(phone, "a")                                                  # lines go, the load stays
    assert chat_record.read_lines(phone, "a") == [] and api._chat_deal(api._ck(phone, "a"))
    assert {c["chat"] for c in api._chat_list(phone)} == {"a", "b"}
    say("make it 14 ton", "a")
    assert next(iter(api.co.deals.values())).load.weight_tonnes == 14
    api.clear_chat(phone, "b")                                                  # nothing left: gone from the list
    assert not api._draft and {c["chat"] for c in api._chat_list(phone)} == {"a"}
    api.delete_chat(phone, "a")                                                 # load and its waiting call go too
    assert not api.co.deals and len(api.call_queue) == 0 and api._chat_list(phone) == []
    assert list((chat_record.DIR / "919822033445" / "deleted").glob("a-*.json"))   # moved, not erased
    monkeypatch.setattr(api.co, "deals", {})
    assert api.restore() == 0                                                   # not back after a restart



def _result(api, booked, price=None, result="accepted", said=""):
    """The voice laptop: takes the next call and reports how it ended. Returns the number called."""
    import asyncio
    item = asyncio.run(api.next_call())
    turns = [{"who": "agent", "text": "भाड़ा नौ हज़ार"}, {"who": "owner", "text": said}] if said else []
    asyncio.run(api.call_result(api.CallResult(number=item["number"], result=result, booked=booked, price=price,
                                               turns=turns)))
    return item["number"]


def _yes(deal):
    return [e["number"] for e in deal.calls if e.get("status") == "yes"]


THREE = "call 9876543210, 9123456780, 9988776655"


def test_every_call_is_told_and_the_others_are_still_called(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    shown = say(THREE, "a")
    assert any("T1 · +919876543210" in t and "T3 · +919988776655" in t for t in shown)
    n1 = _result(api, True, 9000, said="हाँ ठीक है")
    deal = next(iter(api.co.deals.values()))
    assert len(api.call_queue) == 2 and deal.state != "booked" and _yes(deal) == [n1]
    _result(api, False, result="call_back_later", said="अभी गाड़ी चला रहा हूँ")
    told = say("status?", "a")
    assert any("Said yes on the call" in t and "T1" in t for t in told)


def test_each_call_and_the_summary_show_in_the_chat(monkeypatch):
    import asyncio
    api, say = _chat(monkeypatch)
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)
    monkeypatch.setattr(api, "_tell", tell)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say(THREE, "a")
    told.clear()
    _result(api, True, 9500, said="हाँ ठीक है")
    assert "T1" in told[0] and "YES" in told[0] and "₹9,500" in told[0] and 'He said: "हाँ ठीक है"' in told[0]
    _result(api, False, result="call_back_later", said="शाम को कॉल करना")
    assert "T2" in told[1] and "Call again later" in told[1] and "शाम को" in told[1]
    _result(api, True, 9000, said="ठीक है भेज दूँगा")
    summary = told[-1]
    assert "All calls for Delhi → Meerut are done" in summary
    best = summary.split("Best suited")[1]
    assert best.index("T3") < best.index("T1")                                 # the lower price first
    assert "Call again later" in summary and "confirmed T3" in summary and "call again" in summary


def test_terms_call_goes_to_the_owners_who_said_yes_and_the_first_yes_books(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    shown = say("make second call", "a")
    assert any("nobody for the terms call" in t for t in shown) and not len(api.call_queue)
    say(THREE, "a")
    n1, _, n3 = _result(api, True, 9500), _result(api, False, result="busy"), _result(api, True, 9000)
    say("book all", "a")
    queued = [i["number"] for i in api.call_queue._items]
    assert queued == [n3, n1] and all(i["stage"] == "book" for i in api.call_queue._items)   # best (cheapest) first
    _result(api, False, result="terms not accepted: a person calls")              # n3 says no to the terms
    deal = next(iter(api.co.deals.values()))
    assert deal.state != "booked" and "no to the terms" in api._entry(deal, n3)["terms"]
    _result(api, True)                                                         # n1 accepts the terms
    assert deal.state == "booked" and deal.booked_truck == n1 and deal.price == 9500
    assert any("booked" in t for t in say("status?", "a"))
    assert any(n1 in t for t in say("kiska truck book hua?", "a"))
    shown = say("call all", "a")
    assert any("already booked" in t for t in shown) and not len(api.call_queue)


def test_confirmed_by_label_or_number_makes_the_terms_call(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say(THREE, "a")
    _result(api, True, 9500), _result(api, True, 9400), _result(api, True, 9300)
    say("confirmed T2", "a")
    assert [(i["number"], i["stage"]) for i in api.call_queue._items] == [("+919123456780", "book")]
    api.call_queue.clear()
    say("9988776655 and T1 confirmed", "a")
    assert [i["number"] for i in api.call_queue._items] == ["+919988776655", "+919876543210"]
    api.call_queue.clear()
    shown = say("book T9", "a")
    assert any("No call has that label" in t for t in shown) and not len(api.call_queue)


def test_call_again_retries_the_later_missed_and_unclear_ones(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say("call 9876543210, 9123456780, 9988776655, 9811111111", "a")
    _result(api, False, result="call_back_later"), _result(api, False, result="not answered")
    _result(api, False, result="declined"), _result(api, False, result="hung up before deciding")
    say("call again", "a")
    assert [i["number"] for i in api.call_queue._items] == ["+919876543210", "+919123456780", "+919811111111"]
    assert all(i["stage"] == "call" for i in api.call_queue._items)
    api.call_queue.clear()
    say("call T3 again", "a")
    assert [i["number"] for i in api.call_queue._items] == ["+919988776655"]


def test_booking_cancels_the_loads_other_waiting_calls(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say("call 9876543210, 9123456780", "a")
    _result(api, True, 9000), _result(api, True, 9100)
    say("book all", "a")
    _result(api, True)
    assert not len(api.call_queue)


def test_the_calls_come_back_after_a_restart(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say("call 9876543210", "a")
    n1 = _result(api, True, 9000)
    for store in ("_chat_load", "_load_chat"):
        monkeypatch.setattr(api, store, {})
    monkeypatch.setattr(api.co, "deals", {})
    api.restore()
    deal = next(iter(api.co.deals.values()))
    assert _yes(deal) == [n1] and deal.calls[0]["label"] == "T1"
    say("confirmed T1", "a")
    _result(api, True)
    api.co.deals.clear(); api._chat_load.clear(); api._load_chat.clear()
    api.restore()
    deal = next(iter(api.co.deals.values()))
    assert deal.state == "booked" and deal.booked_truck == n1 and deal.price == 9000


def test_ways_of_asking_for_calls():
    from truckmatch.calls import parse
    kind = lambda t: (lambda p: p and (p["stage"], p["mode"]))(parse(t))
    for t in ("call", "call all", "call above", "Call all the above owners", "sabko call karo", "start calling", "call kar do"):
        assert kind(t) == ("call", "list"), t
    for t in ("call 9876543210", "call T2", "call t2 and t5"):
        assert kind(t) == ("call", "one"), t
    for t in ("call again", "call T2 again", "call them again", "retry"):
        assert kind(t) == ("call", "again"), t
    for t in ("book all", "make second call", "confirmed", "these are confirmed", "call the best ones"):
        assert kind(t) == ("book", "best"), t
    for t in ("book 9876543210", "9876543210 confirmed", "T1, T3 booked", "second call to T3", "confirm T1 and T4"):
        assert kind(t) == ("book", "one"), t
    for t in ("call stop", "stop calls", "cancel calls"):
        assert kind(t) == ("call", "stop"), t
    for t in ("booked hai kya?", "is it booked?", "call me tomorrow about price", "kitne call hue", "ok", "stop"):
        assert parse(t) is None, t


def test_the_route_rate_is_kept_changed_and_shown_when_calling(monkeypatch):
    api, say = _chat(monkeypatch)
    say("need truck delhi to meerut 12 ton paint open body tomorrow 40000", "a")
    deal = next(iter(api.co.deals.values()))
    assert deal.load.budget_inr == 40000
    shown = say("rate 42000 kar do", "a")
    assert deal.load.budget_inr == 42000 and any("42,000" in t for t in shown)
    shown = say("call 9876543210", "a")
    assert any("Rate told to the owners: ₹39,900 (5% below your rate ₹42,000" in t for t in shown)
    assert api.call_queue._items[0]["load"]["budget_inr"] == 42000


def test_a_yes_on_a_noisy_call_is_marked_check(monkeypatch):
    import asyncio
    api, say = _chat(monkeypatch)
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)
    monkeypatch.setattr(api, "_tell", tell)
    say("need truck delhi to meerut 12 ton paint open body tomorrow", "a")
    say("call 9876543210, 9123456780", "a")
    item = asyncio.run(api.next_call())
    asyncio.run(api.call_result(api.CallResult(number=item["number"], result="accepted", booked=True, price=9000,
                                               noisy=True, ignored_quiet_turns=2)))
    assert any("⚠ CHECK: noisy call, 2 background voice(s) ignored" in t for t in told), told
    _result(api, True, 8800, said="हाँ ठीक है")                         # a clean call: no mark
    summary = told[-1]
    assert "Best suited" in summary and summary.count("⚠ check") == 1 and "T1" in summary.split("⚠ check")[0].splitlines()[-1]


def test_nobody_agrees_the_three_closest_asks_are_shown(monkeypatch):
    import asyncio
    api, say = _chat(monkeypatch)
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)
    monkeypatch.setattr(api, "_tell", tell)
    say("need truck delhi to meerut 12 ton paint open body tomorrow rate 40000", "a")
    say("call 9876543210, 9123456780, 9988776655, 9811122233", "a")
    for ask in (45000, 42000, 50000, 41000):
        item = asyncio.run(api.next_call())
        asyncio.run(api.call_result(api.CallResult(number=item["number"], result="declined", asked=ask)))
    assert any("wants ₹45,000 (₹5,000 above your rate)" in t for t in told), told
    summary = told[-1]
    assert "Nobody agreed at your rate ₹40,000" in summary, summary
    lines = [l for l in summary.splitlines() if l[:2] in ("1.", "2.", "3.")]
    assert [l.split("₹")[1].split()[0] for l in lines] == ["41,000", "42,000", "45,000"], lines   # 50,000 left out
    assert "T4" in lines[0] and "(+₹1,000)" in lines[0] and "rate 41000" in summary
