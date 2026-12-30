"""The RR agent's check-in call: when it phones, the place the driver names, where that is on the road, and the map.
The map services (OpenStreetMap) are replaced here: no test touches the network."""
from datetime import date, datetime, timedelta, timezone

import pytest

from truckmatch import trip
from truckmatch.calls import build_deal

@pytest.fixture(autouse=True)
def _rr_switched_on(request, monkeypatch):
    """RR is off in the app for now; these tests check how it works once switched on (except those about off)."""
    if "switched_off" not in request.node.name:
        monkeypatch.setenv("TRUCKMATCH_AGENTS_ON", "tezzmax,rr")


# a straight road Sandila (27.07, 80.5) -> Kanpur (26.45, 80.33), about 70 km
ROAD = [[27.07, 80.5], [26.9, 80.45], [26.7, 80.4], [26.45, 80.33]]
ROUTE = {"from": "Sandila", "to": "Kanpur", "a": [27.07, 80.5], "b": [26.45, 80.33], "km": 72.0, "hours": 1.8,
         "points": ROAD, "source": "road"}


def _osrm(km=700.0):
    return {"routes": [{"distance": km * 1000, "geometry": {"coordinates": [[lon, lat] for lat, lon in ROAD]}}]}


def _fake(monkeypatch, places=None, osrm=None, down=False):
    seen = []

    def fetch(url, params=None, timeout=12.0):
        seen.append((url, params))
        if down:
            return None
        if "/route/v1/" in url:
            return osrm
        return places.get((params or {}).get("q", "").lower(), []) if places is not None else []
    monkeypatch.setattr(trip, "fetch", fetch)
    return seen


# ------------------------------------------------------------------ when the RR agent phones
def test_a_long_trip_is_called_seven_hours_after_loading_at_nine_am():
    booked = datetime(2026, 12, 29, 6, 0, tzinfo=timezone.utc)
    due = trip.checkin_at(booked, date(2026, 12, 31), trip_hours=12)
    assert due.astimezone(trip.IST) == datetime(2026, 12, 31, 16, 0, tzinfo=trip.IST)       # 9:00 + 7 h


def test_a_trip_under_five_hours_is_called_twelve_hours_after_the_booking():
    booked = datetime(2026, 12, 29, 6, 0, tzinfo=timezone.utc)
    assert trip.checkin_at(booked, date(2026, 12, 31), trip_hours=4.9) == booked + timedelta(hours=12)
    assert trip.checkin_at(booked, date(2026, 12, 31), trip_hours=5.0).astimezone(trip.IST).hour == 16    # 5 hours is not "under"


def test_the_trip_hours_come_from_the_road_distance_at_a_truck_speed():
    assert trip.truck_hours(200) == 200 / trip.TRUCK_KPH == 5.0


def test_the_trip_is_the_road_between_the_two_cities(monkeypatch):
    _fake(monkeypatch, osrm=_osrm(120))
    r = trip.trip_route("sandila", "kanpur")
    assert r["source"] == "road" and r["km"] == 120.0 and r["hours"] == 3.0 and r["points"][0] == [27.07, 80.5]
    assert r["from"] == "Sandila" and r["to"] == "Kanpur"


def test_if_the_road_service_is_down_the_distance_is_an_estimate_and_says_so(monkeypatch):
    _fake(monkeypatch, down=True)
    r = trip.trip_route("pune", "chennai")                                    # both are in the built-in table
    assert r["source"] == "estimate" and r["km"] > 800 and len(r["points"]) == 2
    with pytest.raises(ValueError):
        trip.trip_route("pune", "nowhereville")                              # a place nobody can find is never guessed


# ------------------------------------------------------------------ what the driver said
@pytest.mark.parametrize("said,place", [
    ("मैं अभी सोराओं के पास हूँ", "सोराओं"), ("I am near Kanpur", "Kanpur"), ("main abhi Unnao toll ke paas hoon", "Unnao toll"),
    ("NH 27 pe hoon", "NH 27"), ("हाँ", ""), ("क्या", ""), ("ok", ""), ("", ""),
    ("पता नहीं", ""), ("pata nahi", ""), ("नहीं बताऊंगा", ""), ("don't know", "")])
def test_the_place_is_taken_out_of_what_the_driver_said(said, place):
    assert trip.clean_place(said) == place


# ------------------------------------------------------------------ where that is on the road
def test_a_point_on_the_road_is_placed_by_km_done_and_left():
    s = trip.snap([tuple(p) for p in ROAD], (26.7, 80.4))
    assert s["off_km"] < 0.5 and 0.5 < s["along_km"] / s["total_km"] < 0.75 and abs(s["total_km"] - 72) < 6


def test_a_point_off_the_road_says_how_far_off():
    s = trip.snap([tuple(p) for p in ROAD], (26.7, 80.9))
    assert 40 < s["off_km"] < 60


def test_of_places_with_the_same_name_the_one_on_the_route_is_taken(monkeypatch):
    far, near = {"lat": "19.0", "lon": "75.0", "display_name": "Unnao, far away"}, {"lat": "26.71", "lon": "80.41", "display_name": "Unnao, UP"}
    seen = _fake(monkeypatch, places={"unnao": [far, near]})
    h = trip.locate("Unnao", ROUTE)
    assert h["found"] and h["name"] == "Unnao, UP" and h["on_route"] and h["off_route_km"] < 5
    assert h["lat"] == 26.71 and h["along_km"] + h["left_km"] == pytest.approx(h["total_km"], abs=0.2)
    assert seen[0][1]["countrycodes"] == "in" and "q" in seen[0][1]       # only the place name goes out, nothing else


def test_a_place_far_from_the_road_is_found_but_marked_off_the_route(monkeypatch):
    _fake(monkeypatch, places={"nagpur": [{"lat": "21.14", "lon": "79.08", "display_name": "Nagpur"}]})
    h = trip.locate("Nagpur", ROUTE)
    assert h["found"] and not h["on_route"] and h["off_route_km"] > 300
    assert "please check" in trip.summary_line(ROUTE, h)


def test_an_unknown_place_or_a_dead_map_service_is_said_plainly_not_invented(monkeypatch):
    _fake(monkeypatch, places={})
    assert trip.locate("Xyzzyville", ROUTE) == {"found": False, "why": "no such place on the map", "place": "Xyzzyville"}
    _fake(monkeypatch, down=True)
    h = trip.locate("Unnao", ROUTE)
    assert not h["found"] and "did not answer" in h["why"]
    assert "Could not place" in trip.summary_line(ROUTE, h)
    assert trip.locate("", ROUTE)["found"] is False


def test_the_road_still_to_go_starts_where_the_driver_is(monkeypatch):
    here = {"lat": 26.7, "lon": 80.4}
    _fake(monkeypatch, osrm={"routes": [{"distance": 30000, "geometry": {"coordinates": [[80.4, 26.7], [80.33, 26.45]]}}]})
    assert trip.remaining_road(here, ROUTE)[0] == [26.7, 80.4]
    _fake(monkeypatch, down=True)                                            # no road service: what is left of the planned road
    rest = trip.remaining_road(here, ROUTE)
    assert rest[-1] == [26.45, 80.33] and len(rest) < len(ROAD) + 1


def test_the_map_page_draws_the_road_the_place_and_what_is_left():
    here = {"found": True, "lat": 26.7, "lon": 80.4, "name": "Unnao", "place": "Unnao"}
    html = trip.map_html(ROUTE, here, [[26.7, 80.4], [26.45, 80.33]], "Sandila → Kanpur")
    assert "leaflet" in html and "openstreetmap" in html and '"place": "Unnao"' in html
    assert "Road still to go" in html and "26.45" in html
    assert "</script><script>alert" not in trip.map_html(ROUTE, {**here, "place": "</script><script>alert(1)"}, None, "x")


# ------------------------------------------------------------------ the RR agent's call
LOAD = {"load_id": "CK1", "shipper_id": "S1", "shipper_name": "Ravi", "phone": "+919800000001", "origin": "pune",
        "destination": "chennai", "weight_tonnes": 25, "truck_type": "open_body",
        "pickup_date": (date.today() + timedelta(days=1)).isoformat(), "company": "Berger", "material": "paint"}


def test_the_rr_agent_opens_the_check_in_call_as_the_rr_transporter_and_asks_where_he_is():
    co, tid = build_deal(LOAD, "+919811100001", stage="checkin", agent="rr")
    text = " ".join(m.text for m in co.outbox)
    assert "रोलिंग रेडियस ट्रांसपोर्टर" in text and "आप अभी कहाँ पर हैं" in text and "बुकिंग कन्फ़र्म है" in text
    assert co.agent == "rr" and co.checkin["load_id"] == "CK1" and not co.deals          # no price, no offer
    assert "₹" not in text and "भाड़ा" not in text


def test_the_tezzmax_agent_does_not_make_check_in_calls():
    co, _ = build_deal(LOAD, "+919811100001", stage="call", agent="tezzmax")
    assert not hasattr(co, "checkin") and "कहाँ पर हैं" not in " ".join(m.text for m in co.outbox)


def test_a_check_in_is_never_made_by_the_tezzmax_agent_or_when_rr_is_switched_off(monkeypatch):
    with pytest.raises(ValueError):
        build_deal(LOAD, "+919811100001", stage="checkin", agent="tezzmax")           # no price offer to a booked driver
    monkeypatch.setenv("TRUCKMATCH_AGENTS_ON", "tezzmax")
    with pytest.raises(ValueError):                                                    # RR off: the call falls to TezzMax, which refuses
        build_deal(LOAD, "+919811100001", stage="checkin", agent="rr")


def test_the_rr_brain_runs_the_check_in_call_and_keeps_the_place(monkeypatch):
    pytest.importorskip("loguru")
    pytest.importorskip("pipecat")
    import asyncio
    from voice.agents import brain_for
    co, tid = build_deal(LOAD, "+919811100001", stage="checkin", agent="rr")

    class Log:
        def owner_turn(self, *a, **k): pass
        def add(self, *a, **k): pass
    b = brain_for(co)(co, tid, Log())
    said, ended = [], []

    async def say(text, why=""): said.append(text)

    async def hang(reason): b.ending = True; ended.append(reason)
    b._say, b._hang_up = say, hang

    async def go():
        await b._on_owner("हाँ")                                                   # no place: asked again
        await b._on_owner("मैं अभी सोराओं के पास हूँ")
    asyncio.run(go())
    assert "समझ नहीं आई" in said[0] and "धन्यवाद" in said[1] and ended == ["location told"]
    assert b.outcome()["place"] == "सोराओं" and b.outcome()["call_result"] == "location told" and not b.outcome()["booked"]


def test_a_toll_or_highway_word_is_dropped_when_the_full_name_is_not_on_the_map(monkeypatch):
    seen = _fake(monkeypatch, places={"unnao": [{"lat": "26.71", "lon": "80.41", "display_name": "Unnao, UP"}]})
    h = trip.locate("Unnao toll plaza", ROUTE)
    assert h["found"] and h["name"] == "Unnao, UP" and h["place"] == "Unnao toll plaza"            # what he said is kept as said
    assert [p["q"] for _, p in seen] == ["Unnao toll plaza", "Unnao"]
    seen = _fake(monkeypatch, places={"unnao": [{"lat": "26.71", "lon": "80.41", "display_name": "Unnao, UP"}]})
    assert trip.locate("उन्नाव टोल", ROUTE)["found"] is False                                       # nothing for it, nothing guessed


def test_a_town_is_placed_exactly_and_not_at_the_hub_the_matching_table_files_it_under(monkeypatch):
    trip._CITY_CACHE.clear()
    seen = _fake(monkeypatch, places={"sandila": [{"lat": "27.07", "lon": "80.52", "display_name": "Sandila"}]})
    assert trip.city_latlon("Sandila") == (27.07, 80.52)                      # not Lucknow's (26.85, 80.95)
    assert trip.city_latlon("sandila") == (27.07, 80.52) and len(seen) == 1   # asked once, then remembered
    assert trip.city_latlon("Pune") == (18.52, 73.857) and len(seen) == 1     # a hub named exactly: the table, no call
    trip._CITY_CACHE.clear()
    _fake(monkeypatch, down=True)
    assert trip.city_latlon("Sandila") == (26.847, 80.947)                    # service down: the hub it is filed under
    assert trip.city_latlon("Nowhereville") is None
