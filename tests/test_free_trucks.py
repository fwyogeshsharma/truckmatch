"""Truck not free now: the questions on the call, what is understood from the answers, how it is kept, and the
"trucks likely free soon near X" list when a load is posted. Also the trip time (driving ~10 hours a day, not round the clock).
Owner phrases here are written for the tests (docs/truck-availability-research.md): check them against real calls."""
import asyncio
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from truckmatch import api, availability, places, trip
from truckmatch.calls import CallQueue
from truckmatch.free_words import FreeTalk, read, status_of, towns, when
from voice.agents.tezzmax.script import VOICE as V
from tests.test_call_model import _call
from tests.test_truck_size import clean_api_state  # noqa: F401

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 31, 11, 0, tzinfo=IST)          # a Thursday


def talk(lines, now=NOW):
    t = FreeTalk(V, now)
    said = []
    for line in lines:
        say, end = t.hear(line)
        said.append(say)
        if end:
            break
    return t, said, end


# ------------------------------------------------------------------ trip time
def test_trip_time_counts_the_nights_a_truck_rests():
    assert trip.truck_hours(200) == 5.0 and trip.truck_hours(400) == 10.0       # one day's driving: km / 40
    assert trip.truck_hours(800) == 34.0                                         # 2 days' driving + one night's rest
    assert 70 < trip.truck_hours(1400) < 80                                      # about 3 days, not 35 hours
    early, likely, late = trip.truck_hours_window(1400)
    assert early <= likely <= late and late > 96                                 # ~300 km a day at worst
    assert trip.duration_words(5) == "about 5 hours" and trip.duration_words(77) == "about 3 days"


# ------------------------------------------------------------------ towns
def test_towns_in_hindi_roman_and_old_names():
    assert places.key_of("बम्बई") == places.key_of("Bombay") == "mumbai"
    assert places.key_of("इलाहाबाद") == "prayagraj" and places.key_of("गुडगाँव") == "gurgaon"
    assert [f["key"] for f in places.find("गाड़ी कानपुर देहात से बम्बई जा रही है")] == ["kanpur dehat", "mumbai"]
    assert places.find("वो घर गया है") == []                                      # गया is "went", not the town
    assert places.lookup("punjab", online=False) is None                          # a state has no single point
    assert towns("आगरा से सूरत जा रही है")["from"] == "agra" and towns("आगरा से सूरत जा रही है")["to"] == "surat"
    assert towns("जयपुर में खाली हो जाएगी")["free"] == "jaipur"
    assert towns("लखनऊ में खड़ी है")["now"] == "lucknow"
    assert towns("Bombay ki taraf nikli hai")["to"] == "mumbai"
    assert towns("गाड़ी पंजाब गई है")["region"] == "punjab"


def test_status_words():
    cases = {"अभी गाड़ी लगी हुई है": "on_trip", "माल भरा है": "on_trip", "रास्ते में है": "on_trip",
             "लोडिंग चल रही है": "loading", "अनलोडिंग की लाइन में है": "unloading_wait", "गाड़ी गैराज में है": "repair",
             "टायर फट गया": "repair", "ड्राइवर नहीं है": "no_driver", "ड्राइवर घर गया है": "no_driver",
             "दूसरी पार्टी का माल लगा है": "booked_elsewhere", "एडवांस ले लिया है": "booked_elsewhere",
             "गाड़ी बेच दी": "inactive", "कल खाली होगी": "free_later", "हाँ": "unknown"}
    for text, st in cases.items():
        assert status_of(text) == st, text


# ------------------------------------------------------------------ time words
def _day(w):
    return w["from"].astimezone(IST).date(), w["to"].astimezone(IST).date()


def test_hindi_time_words_become_windows():
    assert _day(when("परसों", NOW)) == (date(2027, 1, 2), date(2027, 1, 2))
    w = when("कल शाम तक", NOW)
    assert w["from"].hour == 16 and w["to"].hour == 21 and w["from"].date() == date(2027, 1, 1) and w["say"] == "कल शाम तक"
    assert _day(when("दो तीन दिन लगेंगे", NOW)) == (date(2027, 1, 2), date(2027, 1, 3))
    assert _day(when("हफ्ते भर में", NOW)) == (date(2027, 1, 5), date(2027, 1, 8))
    assert _day(when("अगले हफ्ते", NOW)) == (date(2027, 1, 4), date(2027, 1, 10))
    assert _day(when("5 तारीख को", NOW)) == (date(2027, 1, 5), date(2027, 1, 5))    # past this month: next month
    assert _day(when("पाँच तारीख", NOW)) == (date(2027, 1, 5), date(2027, 1, 5))
    assert _day(when("सोमवार को", NOW)) == (date(2027, 1, 4), date(2027, 1, 4))
    assert _day(when("parso tak", NOW)) == (date(2027, 1, 2), date(2027, 1, 2))
    assert when("पता नहीं", NOW) == {"unknown": True, "raw": "पता नहीं"}
    assert when("एक महीना लगेगा", NOW)["beyond"] and when("होली के बाद", NOW)["beyond"]
    assert when("कल खाली हुई थी", NOW)["past"]
    assert when("हाँ जी", NOW) is None
    assert when("शायद परसों", NOW)["conf"] < when("परसों", NOW)["conf"] < when("पक्का परसों", NOW)["conf"]


def test_late_night_kal_is_tomorrow_in_india():
    late = datetime(2026, 12, 31, 18, 45, tzinfo=timezone.utc)                   # 1 Jan, 00:15 in India
    assert _day(when("कल", late)) == (date(2027, 1, 2), date(2027, 1, 2))


def test_a_call_back_time_is_not_a_free_time():
    got = read("दो दिन बाद फोन करना", NOW)
    assert "callback" in got and "when" not in got


# ------------------------------------------------------------------ the questions
def test_on_trip_three_questions_then_a_closing_line_that_says_it_back():
    t, said, end = talk(["अभी गाड़ी लगी हुई है", "आगरा से सूरत जा रही है", "परसों तक", "हाँ चाहिए"])
    assert said[0].endswith(V["free_q_route"]) and said[1].endswith("सूरत में कब तक खाली हो जाएगी?")
    assert said[2].endswith("सूरत से वापसी का माल चाहिए क्या?")
    assert end and said[3] == "ठीक है जी, गाड़ी परसों तक सूरत में खाली होगी, नोट कर लिया। माल होगा तो हम आपको कॉल करेंगे। धन्यवाद।"
    r = t.result()
    assert (r["status"], r["trip_from"], r["trip_to"], r["free_city"], r["wants_return"]) == ("on_trip", "agra", "surat", "surat", "yes")
    assert r["conf_level"] == "medium" and r["free_city_said"]                    # he answered "सूरत में कब तक" with a time
    assert len({s.split("।")[0] for s in said[:3]}) == 3                          # the "अच्छा जी / ठीक है" words vary


def test_what_he_already_said_is_not_asked():
    t, said, end = talk(["Agra se Surat jaa rahi, Surat me khali hogi parson tak", "nahi apna maal hai"])
    assert said[0].endswith(V["free_q_return_city"].format(city="सूरत")) and end
    assert t.result()["wants_return"] == "no" and t.asked == ["return"]


def test_repair_asks_where_it_is_and_when_it_is_ready():
    t, said, end = talk(["गाड़ी गैराज में है", "लखनऊ में", "दो तीन दिन लगेंगे"])
    assert said[0].endswith(V["free_q_where_now"]) and said[1].endswith(V["free_q_when_repair"])
    assert end and "दो-तीन दिन में लखनऊ में तैयार होगी" in said[2] and t.result()["free_city"] == "lucknow"


def test_unloading_queue_and_return_load_town():
    t, said, end = talk(["लुधियाना में अनलोडिंग की लाइन लगी है, कल शाम तक खाली हो जाएगी", "हाँ दिल्ली का मिल जाए तो"])
    r = t.result()
    assert end and (r["status"], r["free_city"], r["return_to"], r["wants_return"]) == ("unloading_wait", "ludhiana", "delhi", "yes")


def test_it_stops_when_he_is_busy_sold_or_free_only_after_a_month():
    t, said, end = talk(["दूसरी पार्टी का माल लगा है", "पता नहीं", "भाई अभी बिजी हूँ"])
    assert said[1].endswith(V["free_q_when_booked"])                              # "पता नहीं" to where: when is still asked
    assert end and said[-1] == V["end_busy"]
    t, said, end = talk(["गाड़ी बेच दी"])
    assert end and said == [V["free_close_inactive"]] and t.result()["status"] == "inactive"
    t, said, end = talk(["ड्राइवर घर गया है, होली के बाद आएगा"])
    assert end and said == [V["end_not_free"]] and t.result()["beyond"]


def test_at_most_three_questions_and_two_empty_answers_close():
    t, said, end = talk(["कल से गाड़ी खाली होगी", "हम्म", "अच्छा"])
    assert end and len(t.asked) == 2 and said[-1] == "ठीक है जी, गाड़ी कल खाली होगी, नोट कर लिया। माल होगा तो हम आपको कॉल करेंगे। धन्यवाद।"
    t, said, end = talk(["गाड़ी लोड है", "जयपुर जा रही है", "परसों", "हाँ", "और कुछ?"])
    assert end and len(t.asked) == 3 and len(said) == 4


def test_repeat_and_silence_say_the_question_again():
    t = FreeTalk(V, NOW)
    first, _ = t.hear("गाड़ी लोड है")
    again, end = t.hear("क्या बोला", "repeat")
    assert first.endswith(again) and not end and t.asked == ["where"]
    line, end = t.silent()
    assert line == again and not end
    line, end = t.silent()
    assert end and line == V["end_not_free"]


# ------------------------------------------------------------------ on the call
def test_on_the_call_the_answers_go_with_the_result():
    b, _, said = _call(["गाड़ी लोड है", "आगरा से सूरत जा रही है", "परसों तक", "नहीं"])
    out = b.outcome()
    assert b.ending and out["call_result"] == "truck not free now, call again later" and not out["booked"]
    assert out["free"]["free_city"] == "surat" and out["free"]["wants_return"] == "no" and out["free"]["free_from"]
    assert "सूरत में खाली होगी" in said[-1]


# ------------------------------------------------------------------ kept, and listed near a load
def _free(city, day, conf=0.5, level="medium", status="on_trip", ret="yes"):
    d = datetime.combine(day, datetime.min.time(), tzinfo=IST)
    return {"status": status, "free_city": city, "free_city_said": True, "free_from": (d + timedelta(hours=6)).isoformat(),
            "free_likely": (d + timedelta(hours=14)).isoformat(), "free_to": (d + timedelta(hours=22)).isoformat(),
            "confidence": conf, "conf_level": level, "wants_return": ret, "when_say": "परसों"}


def test_trucks_free_near_a_town_by_a_date():
    now = NOW.astimezone(timezone.utc)
    availability.record("+919800000101", _free("jaipur", date(2027, 1, 2)), truck_no="RJ14 1234", now=now)
    availability.record("+919800000102", _free("ajmer", date(2027, 1, 2)), now=now)          # ~130 km road: too far
    availability.record("+919800000103", _free("kishangarh", date(2027, 1, 2), level="low"), now=now)
    availability.record("+919800000104", _free("jaipur", date(2027, 1, 6)), now=now)        # free after the load date
    availability.record("+919800000105", _free("jaipur", date(2027, 1, 1)), now=now)
    availability.record("+919800000105", {"status": "booked_elsewhere"}, now=now + timedelta(hours=1))   # newer: taken
    found = availability.free_near("Jaipur", date(2027, 1, 2), now=now + timedelta(hours=2))
    assert [r["phone"] for r in found] == ["+919800000101"]
    assert availability.latest("+919800000105")["status"] == "booked_elsewhere"
    assert availability.free_near("Jaipur", date(2027, 1, 2), now=now + timedelta(days=5)) == []    # expired
    lines = availability.chat_lines("jaipur", date(2027, 1, 2), now=now + timedelta(hours=2))
    assert lines.startswith("Trucks likely free soon near Jaipur by 02 Jan") and "RJ14 1234" in lines
    assert "wants a return load" in lines and "Ph:" not in lines                  # never taken as the list "call" dials


def test_describe_for_the_chat():
    free = {**_free("surat", date(2027, 1, 2)), "trip_from": "agra", "trip_to": "surat"}
    assert availability.describe(free) == "on a trip, Agra → Surat, free in Surat around 02 Jan, wants a return load"


@pytest.fixture()
def chat(monkeypatch, clean_api_state):  # noqa: F811
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)

    async def deliver():
        told.extend(m.text for m in api.co.outbox)
        api.co.outbox.clear()
        return []
    monkeypatch.setattr(api, "_tell", tell)
    monkeypatch.setattr(api, "_deliver_and_push", deliver)
    monkeypatch.setattr(api, "call_queue", CallQueue())
    monkeypatch.setattr(api, "company_choices", lambda p: ["Berger", "Raydean", "Bajrang Wire"])

    def say(text, chat_id="g1"):
        told.clear()
        asyncio.run(api._handle_ws("+919800000123", chat_id, text, "Test"))
        return "\n".join(told)
    return say


def test_call_result_keeps_it_and_the_next_load_lists_it(chat):
    chat("Need truck Mumbai to Delhi 12 ton paint")
    chat("berger")
    chat("25 ton")
    chat("call 9876500011")
    chat("ok")
    item = asyncio.run(api.next_call())
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)
    api._tell = tell
    free = {**_free("jaipur", date.today()), "trip_from": "delhi", "trip_to": "jaipur"}     # the new load has no date: today
    asyncio.run(api.call_result(api.CallResult(number=item["number"], result="truck not free now, call again later",
                                               call_id="c1", trace={"free": free})))
    assert any("Truck: on a trip, Delhi → Jaipur, free in Jaipur" in t for t in told), told
    assert availability.latest(item["number"])["free_city"] == "jaipur"
    out = chat("Need truck Jaipur to Pune 10 ton paint", chat_id="g2")
    assert "Trucks likely free soon near Jaipur" in out and item["number"] in out


# ------------------------------------------------------------------ many owner conversations, through the call brain
def test_these_start_the_questions_and_these_do_not():
    from truckmatch.owner_queries import call_intent
    for t in ("नहीं, गाड़ी खाली नहीं है", "अभी गाड़ी लगी हुई है", "गाड़ी गैराज में है", "ड्राइवर नहीं है", "दूसरी पार्टी का माल लगा है",
              "माल भरा है", "लोडिंग चल रही है", "अनलोडिंग में है", "गाड़ी बेच दी", "कल से गाड़ी खाली होगी", "gaadi lagi hui hai", "हफ्ते भर में", "पांच तारीख को मुंबई में खाली होगी"):
        assert call_intent(t) == "not_free", t
    for t in ("नहीं", "हाँ गाड़ी खाली है", "गाड़ी खाली नहीं है क्या", "लोडिंग में कितना टाइम लगेगा", "गाड़ी कब खाली होगी"):
        assert call_intent(t) != "not_free", t


# (owner lines, status, free town, free day (days from today) or None, return load, the closing line has)
SCENARIOS = [
    (["नहीं, गाड़ी खाली नहीं है", "दिल्ली से जयपुर जा रही है", "परसों", "हाँ"], "on_trip", "jaipur", 2, "yes", "परसों जयपुर में खाली"),
    (["अभी गाड़ी लगी हुई है", "कानपुर से मुंबई", "दो तीन दिन लगेंगे", "नहीं अपना माल है"], "on_trip", "mumbai", 2, "no", "मुंबई में खाली"),
    (["माल भरा है, सूरत जा रही है", "कल शाम तक", "हाँ अहमदाबाद का मिल जाए तो"], "on_trip", "surat", 1, "yes", "कल शाम तक सूरत में"),
    (["gaadi lagi hui hai", "Agra se Pune ja rahi", "parso tak", "haan chahiye"], "on_trip", "pune", 2, "yes", "पुणे में खाली"),
    (["रास्ते में है", "बम्बई जा रही है", "पता नहीं", "हाँ"], "on_trip", "mumbai", None, "yes", "मुंबई में खाली"),
    (["लोडिंग चल रही है, उन्नाव में", "कोलकाता जाएगी", "हफ्ते भर में", "हाँ"], "loading", "kolkata", 5, "yes", "हफ्ते भर में कोलकाता"),
    (["लुधियाना में अनलोडिंग की लाइन लगी है", "कल तक", "हाँ दिल्ली का"], "unloading_wait", "ludhiana", 1, "yes", "लुधियाना में खाली"),
    (["अनलोडिंग में है", "नागपुर में", "आज शाम तक", "नहीं"], "unloading_wait", "nagpur", 0, "no", "आज शाम तक नागपुर में"),
    (["गाड़ी गैराज में है", "लखनऊ में", "परसों तक ठीक हो जाएगी"], "repair", "lucknow", 2, "unknown", "लखनऊ में तैयार होगी"),
    (["टायर फट गया, वर्कशॉप में है", "कानपुर", "कल"], "repair", "kanpur", 1, "unknown", "कल कानपुर में तैयार"),
    (["ड्राइवर नहीं है", "इंदौर में खड़ी है", "दो दिन में आ जाएगा"], "no_driver", "indore", 2, "unknown", "इंदौर में तैयार"),
    (["दूसरी पार्टी का माल लगा है", "जयपुर में खाली होगी", "सोमवार को", "हाँ"], "booked_elsewhere", "jaipur", None, "yes", "सोमवार को जयपुर"),
    (["कल से गाड़ी खाली होगी", "पानीपत में", "हाँ"], "free_later", "panipat", 1, "yes", "कल पानीपत में खाली"),
    (["5 तारीख को मुंबई में खाली होगी", "हाँ जी"], "free_later", "mumbai", None, "yes", "पाँच तारीख को मुंबई में"),
    (["अगले हफ्ते फ्री होगी", "भिवंडी में", "नहीं"], "free_later", "bhiwandi", None, "no", "अगले हफ्ते भिवंडी में"),
    (["गाड़ी बेच दी"], "inactive", "", None, "unknown", "जानकारी के लिए धन्यवाद"),
    (["ड्राइवर घर गया है, होली के बाद आएगा"], "no_driver", "", None, "unknown", "फिर कभी कॉल करेंगे"),
    (["गाड़ी लगी हुई है", "भाई अभी बिजी हूँ"], "on_trip", "", None, "unknown", "बाद में कॉल करेंगे"),
    (["गाड़ी लगी हुई है", "बाद में बात करो"], "on_trip", "", None, "unknown", "बाद में कॉल करेंगे"),
    (["गाड़ी लगी हुई है", "हम्म", "अच्छा"], "on_trip", "", None, "unknown", "फिर कभी कॉल करेंगे"),
]


@pytest.mark.parametrize("lines,status,city,day,ret,closing", SCENARIOS, ids=[s[0][0][:24] for s in SCENARIOS])
def test_owner_conversations_on_the_call(lines, status, city, day, ret, closing):
    b, _, said = _call(lines)
    assert b.ending, said
    out = b.outcome()
    free = out["free"]
    assert out["call_result"] == "truck not free now, call again later" and not out["booked"]
    assert free["status"] == status, free
    assert free["free_city"] == city, free
    assert free["wants_return"] == ret, free
    if day is not None:
        start = datetime.fromisoformat(free["free_from"]).astimezone(IST).date()
        assert (start - datetime.now(IST).date()).days == day, free
    assert closing in said[-1], said[-1]
    assert free["questions"] <= 3 and len(said) <= 5                       # short: at most 3 questions and a closing line
    assert all(q.count("?") <= 1 for q in said)                            # one question at a time


def test_every_question_is_short_and_the_same_one_is_never_asked_twice():
    for lines, *_ in SCENARIOS:
        b, _, said = _call(lines)
        qs = [s for s in said if s.endswith("?")]
        assert len(qs) == len(set(qs)), said
        assert all(len(q.split()) <= 12 for q in qs), qs
        assert len(b.free.asked) == len(set(b.free.asked))


def test_noted_line_never_names_a_town_he_did_not_say():
    b, _, said = _call(["गाड़ी लगी हुई है", "पता नहीं", "परसों", "हाँ"])
    assert "में खाली" not in said[-1] and "परसों" in said[-1] and b.outcome()["free"]["free_city"] == ""


def test_a_bare_no_still_ends_the_call_at_once():
    b, _, said = _call(["नहीं"])
    assert b.ending and b.free is None and len(said) == 1
