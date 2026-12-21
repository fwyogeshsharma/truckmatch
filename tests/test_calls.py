from datetime import date

from truckmatch import calls
from truckmatch.calls import CallQueue, build_deal, call_number, command_of, listed_trucks
from truckmatch.route_history import format_truck_list


def test_only_a_complete_mobile_number_is_accepted():
    for text in ('call 9876543210', 'Call "+91 98765-43210"', 'call 09876543210', 'call 919876543210'):
        assert call_number(text) == "+919876543210"
    for text in ("call 98765", "call 987654321012", "call 1234567890", "call me at 9876543210", "call karo"):
        assert call_number(text) is None


def test_commands():
    for text in ("call all", "Call all transporter", "call all trucks", "call 'all'", "call above", "Call the above",
                 "call all above", "call above owners", "call all truck owners"):
        assert command_of(text) == "all"
    assert command_of("call stop") == command_of("stop calling") == "stop"
    assert command_of("call 98765") == "one"
    assert command_of("call karo") is None and command_of("call all the people tomorrow") is None
    assert command_of("call above 5000 rate") is None and command_of("call me above") is None


def test_numbers_come_from_the_truck_list():
    row = {"truck_no": "MH12AB1234", "name": "Ramesh", "phone": "9876543210", "capacity": "12 MT",
           "pickup": "Pune", "destinations": ["Chennai"], "verified": True}
    text = "No trucks. Contact us on +919000000009.\n" + format_truck_list(
        [row, row, {**row, "phone": "9123456780", "name": "", "truck_no": ""}])
    assert listed_trucks(text) == [{"number": "+919876543210", "name": "Ramesh", "truck_no": "MH12AB1234"},
                                   {"number": "+919123456780", "name": "", "truck_no": ""}]


def test_the_call_offers_the_posted_load():
    load = {"load_id": "L9", "shipper_id": "S", "shipper_name": "x", "phone": "+919000000002", "origin": "lucknow",
            "destination": "kanpur", "weight_tonnes": 8, "truck_type": "container",
            "pickup_date": date.today().isoformat()}
    co, truck_id = build_deal(load, "+919876543210")
    assert co.deals["L9"].load.destination == "kanpur"
    assert co.outbox and co.outbox[0].to == "+919876543210" and truck_id in co.trucks


def test_queue_hands_out_in_order_and_drops_stale_requests(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(calls.time, "monotonic", lambda: now[0])
    q = CallQueue()
    q.put([{"number": "1"}, {"number": "2"}, {"number": "3"}])
    assert q.take()["number"] == "1"
    assert q.take()["number"] == "2"
    now[0] += calls.IDLE_TTL_SECS + 1
    assert q.take() is None and len(q) == 0


def test_only_the_exact_number_may_be_called():
    from voice.agent.phone_link import may_call, same_number
    assert same_number("+91 98765 43210", "+919876543210") and same_number("9876543210", "+919876543210")
    for other in ("", "987654321", "98765432101", "9876543211", "+1 9876543210"):
        assert not same_number(other, "+919876543210")
        assert not may_call(other, "+919876543210")
    assert may_call("Ramesh Transport", "+919876543210")      # saved contact: Phone Link shows the name


def test_phone_company_recording_is_not_an_owner():
    from truckmatch.owner_queries import call_intent
    for text in ("कृपया कुछ समय पश्चात प्रयास करे तो नंबर यू हेव डाल", "the number you are calling is switched off"):
        assert call_intent(text) == "unreachable"
    for text in ("कुछ समय बाद बताता हूँ", "नंबर कहाँ से मिला", "हाँ चलेगा"):
        assert call_intent(text) != "unreachable"
