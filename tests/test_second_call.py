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
    assert len(groups) == 7 and co.second_call["groups"] == groups and co.second_call["asks"] == asks
    lines = [m.text for m in co.outbox]
    assert len(lines) == 1 and "Berger" not in lines[0] and "पुणे से चेन्नई" in lines[0]
    assert "सात शर्तें और सावधानियाँ" in lines[0] and "सुनना चाहेंगे" in lines[0]
    assert all(m.to == "+919811111111" and m.role == "carrier" for m in co.outbox)
    assert "₹" not in lines[0] and "रुपये" not in lines[0]


def test_the_amounts_and_the_payment_are_read_with_the_terms():
    """Decided 2026-12-30: the Berger terms say the amounts; the payment is the last part; the booking company's agent, not RR."""
    groups = companies.second_call_groups("Berger")
    said = "".join(groups)
    for must in ("तीन सौ रुपये मुंशियाना", "किराए पर भी", "लोकल दुकानों", "सौ रुपये के सेफ़्टी शूज़", "सौ रुपये का सेफ़्टी हेलमेट",
                 "लोडिंग के आख़िर में लेबर पाँच सौ रुपये डाला चार्ज", "पैन कार्ड और कैंसल चेक", "बुकिंग कंपनी का एजेंट इसकी जाँच",
                 "बारह सौ रुपये हॉल्टिंग", "पाँच हज़ार रुपये पेनल्टी", "स्टॉपर", "डिजिलॉकर"):
        assert must in said, must
    assert "रोलिंग रेडियस" not in said and "फ़ील्ड एक्ज़ीक्यूटिव" not in said
    assert "अस्सी प्रतिशत एडवांस" in groups[-1] and "डैमेज रिपोर्ट" in groups[-1] and "दस से पंद्रह दिन" in groups[-1]
    pay = companies.second_call_payment("Berger")
    assert "अस्सी प्रतिशत एडवांस" in pay and "पीओडी और डैमेज रिपोर्ट" in pay and "और दिन लग सकते हैं" in pay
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
    for must in ("## Second call", "book <number>", "munshiyana, ₹300", "₹200 to ₹300 each", "Daala charge ₹500", "80% advance",
                 "₹1200", "₹5000", "stopper", "300 rs givein by the truck driver", "tirpal 5000 penelty", "PAN card",
                 "₹200 per plywood goes to the owner", "booking company's agent", "wants to listen"):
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


def test_on_the_second_call_the_owner_is_told_amounts_the_booking_rate_and_where_to_buy():
    from truckmatch.llm import T
    b, said, why = _second(["हाँ सुनाइए", "मुंशियाना कितना देना होगा", "सेफ्टी शूज कहाँ मिलेंगे", "कैप किधर मिलेगा",
                            "डाला चार्ज कितना है", "मेरी बुकिंग कितने में हुई है", "भाई गाड़ी का बीमा कौन करेगा"])
    assert said[1].startswith("ड्राइवर को बुकिंग कंपनी के एजेंट को तीन सौ रुपये मुंशियाना") and "प्लाईवुड" not in said[1]
    nxts = [w.strip() for w in T["voice"]["book_next"].split("|")]
    head = lambda x: min((x.split(w)[0] for w in nxts), key=len)
    assert "लोकल दुकानों" in said[2] and head(said[2]) == head(said[3])          # a cap is the helmet
    assert all(any(w in x for w in nxts) for x in said[1:7])                       # each answer: on to the next term
    assert len({next(w for w in nxts if w in x) for x in said[1:5]}) >= 3          # not the same words every time
    assert "सौ रुपये के सेफ़्टी शूज़" in said[2] and "एजेंट" in said[2]               # where, with the amount
    assert said[4].startswith("लोडिंग के आख़िर में लेबर पाँच सौ रुपये डाला चार्ज")
    assert said[5].startswith("आपकी बुकिंग उसी रकम पर कन्फ़र्म हुई है, जो आपने हमारे एजेंट से तय की थी") and "रुपये" not in head(said[5])
    assert said[6].startswith(T["voice"]["book_tell"]) and "दोबारा कॉल" in said[6] and "पुष्टि" in said[6]
    assert b.part == 6 and not b.accepted                                         # each answer moved the terms on
    b, said, why = _second(["हाँ सुनाइए", "आज मौसम कैसा है"])                      # no model: our agent, then on
    assert said[-1].startswith(T["voice"]["book_tell"])
    b, said, why = _second(["रेट क्या है"])                                        # before the terms too
    assert said[-1].startswith(T["voice"]["book_rate_told"])
    b, said, why = _second(["हाँ सुनाइए", "कितने दिन लगेंगे"])
    assert said[-1] != T["voice"]["book_rate_agent"]                              # a time, not an amount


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
    for comp, size, n in (("Berger", "25 ton", "सात शर्तें"), ("Raydean", "20 feet", "एक शर्त"), ("Bajrang Wire", "25 ton", "")):
        L = Load("L1", "S1", "Ravi", "+919999000111", "lucknow", "kanpur", 12, "open_body", date(2026, 12, 30),
                 material="paint", company=comp, truck_size=size, budget_inr=40580)
        d = L.to_dict()
        d["pickup_date"] = L.pickup_date.isoformat()
        co, tid = build_deal(d, "+919811111111", stage="book")
        first = co.outbox[0].text
        assert "लखनऊ से कानपुर, तीस दिसंबर की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो गई है" in first, first
        assert "रुपये" not in first and "हज़ार" not in first                 # no price on the second call
        assert (n in first) if n else "बुकिंग पक्की कर दें?" in first         # each company's own terms


def _second_with_model(lines, answer):
    """The second call with a stand-in model that picks `answer` for every question."""
    from voice.agent.brain import TruckMatchBrain
    from voice.agent.trace import CallTrace
    co, tid = build_deal(LOAD, "+919811111111", stage="book")
    asked = []

    class Model:
        online, local = True, True

        def match_term(self, text, terms):
            asked.append((text, len(terms)))
            if answer == "down":
                raise TimeoutError
            return answer
    co.llm.__class__ = type("M", (co.llm.__class__,), {"online": True, "match_term": Model.match_term})
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))
    said = []

    async def say(text, w=""):
        said.append(text)

    async def hang(reason):
        b.ending = True
    b._say, b._hang_up = say, hang
    b._drain_mine()

    async def run():
        for t in lines:
            await b._on_owner(t)
    asyncio.run(run())
    return b, said, asked


def test_a_question_the_model_matches_to_a_term_gets_that_terms_own_words():
    from truckmatch.llm import T
    groups = companies.second_call_groups("Berger")
    b, said, asked = _second_with_model(["हाँ सुनाइए", "गाड़ी का बीमा कौन देखेगा"], "part:2")
    assert asked and asked[0][1] == 7
    assert said[-1].startswith(groups[2]) and f' {groups[1]} ' in said[-1] and b.part == 1


def test_an_unrelated_question_is_told_so_and_a_related_one_goes_to_our_agent():
    from truckmatch.llm import T
    b, said, _ = _second_with_model(["हाँ सुनाइए", "आज मौसम कैसा है"], "unrelated")
    assert said[-1].startswith(T["voice"]["book_unrelated"]) and "एजेंट" not in said[-1] and not b.ending
    assert said[-1].endswith(T["voice"]["book_continue_q"]) and b.part == 0       # shall I go on with the terms?
    groups = companies.second_call_groups("Berger")
    b, said, _ = _second_with_model(["हाँ सुनाइए", "आज मौसम कैसा है", "क्रिकेट कौन जीता", "हाँ"], "unrelated")
    assert not b.ending and said[-1].endswith(f'{groups[1]} {T["voice"]["book_ok"]}')   # where it stopped
    b, said, _ = _second_with_model(["हाँ सुनाइए", "आज मौसम कैसा है", "नहीं"], "unrelated")
    assert said[-1] == T["voice"]["book_skip"] and b.part == len(groups) and not b.ending          # no: the final yes
    b, said, _ = _second_with_model(["हाँ सुनाइए", "गाड़ी कितने बजे पहुँचानी है"], "related")
    assert said[-1].startswith(T["voice"]["book_tell"]) and "दोबारा कॉल" in said[-1]
    b, said, _ = _second_with_model(["हाँ सुनाइए", "गाड़ी कितने बजे पहुँचानी है"], "down")   # model down: our agent
    assert said[-1].startswith(T["voice"]["book_tell"])
    b, said, _ = _second_with_model(["हाँ सुनाइए", "गाड़ी कितने बजे पहुँचानी है"], "part:99")  # a part that is not there
    assert said[-1].startswith(T["voice"]["book_tell"])


def test_the_models_pick_is_read_in_the_forms_it_writes():
    from truckmatch.llm import LLM
    l = LLM.__new__(LLM)
    l.local, l.client = True, None
    for raw, want in (('{"answer": "part:3"}', "part:3"), ('{"answer": "part:<6>"}', "part:6"), ('{"answer": "unrelated"}', "unrelated"),
                      ('{"answer": "related"}', "related"), ('{"answer": "part:9"}', None), ('nonsense', None)):
        l._ask = lambda p, as_json=False, timeout=None, raw=raw: raw
        assert l.match_term("x", ["a"] * 7) == want, raw


def test_shall_i_go_on_counts_only_for_the_next_reply():
    """After "unrelated... shall I go on?" he asks something else: a later no is a no to the terms, not "skip the rest"."""
    from truckmatch.llm import T
    b, said, _ = _second_with_model(["हाँ सुनाइए", "आज मौसम कैसा है", "डाला कितना है", "नहीं, ये नहीं होगा"], "unrelated")
    assert b.call_result == "terms not accepted: a person calls" and said[-1] == T["voice"]["book_declined"]


def test_raydean_second_call_says_the_halting_amount():
    groups = companies.second_call_groups("Raydean")
    assert len(groups) == 1 and "दो से चार दिन" in groups[0] and "पंद्रह सौ रुपये हॉल्टिंग" in groups[0]
    from voice.agent.brain import TruckMatchBrain
    from voice.agent.trace import CallTrace
    co, tid = build_deal({**LOAD, "company": "Raydean"}, "+919811111111", stage="book")
    b = TruckMatchBrain(co, tid, CallTrace("test", {}))
    said = []

    async def say(text, w=""):
        said.append(text)
    b._say = say
    b._drain_mine()
    asyncio.run(b._on_owner("हाँ सुनाइए"))
    asyncio.run(b._on_owner("हॉल्टिंग कितना मिलेगा"))
    assert "पंद्रह सौ रुपये हॉल्टिंग" in said[-1]

