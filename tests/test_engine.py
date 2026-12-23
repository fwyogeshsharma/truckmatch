from datetime import date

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

    async def tell(phone, text):
        told.append(text)
    monkeypatch.setattr(api, "_tell", tell)
    monkeypatch.setattr(api.co, "deals", {})
    monkeypatch.setattr(api, "_pending", {})
    api.call_queue.clear()

    def say(text):
        r = asyncio.run(api._handle_text_ws("9822033445", text, "Apex"))
        return told + [m["text"] for m in r.get("sent", [])] + r.get("problems", [])
    return api, say


def test_left_out_details_use_defaults_and_remind(monkeypatch):
    api, say = _chat(monkeypatch)
    shown = say("need truck delhi to meerut 12 ton")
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
    shown = say("need truck delhi to meerut 12 ton open body tomorrow paint")
    assert not any("Not given" in t for t in shown) and not api._pending
    shown = say("need truck delhi to meerut")
    assert shown[0].startswith("Weight is required") and any("open body will be used" in t for t in shown)
