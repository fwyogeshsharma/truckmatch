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
    assert deal.state == "booked" and deal.price <= deal.ceiling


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
