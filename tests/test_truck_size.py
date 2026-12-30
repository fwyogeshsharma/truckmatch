"""First call: the owner is asked if he has the truck wanted (size and type); a company's own sizes are enforced."""
import tempfile
from datetime import date
from pathlib import Path

import pytest

from truckmatch import companies
from truckmatch.calls import CallQueue
from truckmatch.schemas import Load
from truckmatch.llm import LLM, T

V = companies.truck_verdict


@pytest.mark.parametrize("text, want", [
    ("हाँ 25 टन है", "fits"), ("पच्चीस टन", "fits"), ("18 ton open body", "fits"), ("9 ton", "fits"), ("चौदह चक्के की गाड़ी", "fits"),
    ("12 wheeler", "fits"), ("दस चक्के", "fits"), ("6 wheel", "fits"), ("10 wheeler", "fits"), ("तीस टन है", "fits"), ("12 ton", "nofit"), ("20 ton", "nofit"), ("16 wheel", "nofit"), ("13 wheel", "nofit"), ("8 wheel", "nofit"),
    ("container hai", "nofit"), ("कंटेनर है", "nofit"), ("ट्रेलर", "nofit"), ("हाँ चलेगा", None), ("ठीक है", None)])
def test_berger_takes_9_18_25_ton_which_are_6_10_12_wheel_or_14_wheel_open_body(text, want):
    assert V("Berger", text) == want


@pytest.mark.parametrize("text, want", [("चालीस टन", "fits"), ("10 ton", "fits"), ("पचास टन है", "nofit"), ("आठ टन", "nofit"),
                                        ("container", "nofit"), ("हाँ", None)])
def test_bajrang_wire_takes_10_to_40_ton_open_body(text, want):
    assert V("Bajrang Wire", text) == want


@pytest.mark.parametrize("text, want", [("बीस फुट", "fits"), ("17 feet", "fits"), ("40 ft", "fits"), ("पंद्रह फीट", "nofit"),
                                        ("45 feet", "nofit"), ("trailer hai", "nofit"), ("डाला गाड़ी है", None)])
def test_raydean_takes_17_to_40_feet_open_daala(text, want):
    assert V("Raydean", text) == want


def test_a_plain_yes_or_no_counts_only_after_the_question_was_asked():
    assert V("Berger", "हाँ", "accept") is None                              # his yes to the offer is not an answer yet
    assert V("Berger", "हाँ", "accept", asked=True) == "fits"
    assert V("Berger", "नहीं", "reject", asked=True) == "nofit"
    assert V("Berger", "भाड़ा बढ़ाओ", "counter", asked=True) is None         # a counter is not an answer: ask again
    assert V("Berger", "पता नहीं", "reject", asked=True) is None             # "I don't know" is not a no


def test_a_company_without_sizes_only_goes_by_his_yes_or_no():
    for company in ("Acme", ""):
        assert V(company, "हाँ", "accept", asked=True) == "fits" and V(company, "नहीं है", "reject", asked=True) == "nofit"
        assert V(company, "हाँ 50 टन है", "accept") is None                  # nothing to check a size against


def test_sizes_are_read_from_words_and_digits():
    assert companies.sizes_in("पच्चीस टन और बारह चक्के") == [(25.0, "tonnes"), (12.0, "wheels")]
    assert companies.sizes_in("25ton 20 feet") and companies.sizes_in("बीस फीट") == [(20.0, "feet")]
    assert companies.sizes_in("हाँ चलेगा") == [] and companies.sizes_in("") == []


def test_each_company_asks_in_its_own_words_and_the_rest_from_the_load():
    assert [companies.truck_ask_key(c) for c in ("Berger", "Bajrang Wire", "Raydean", "Acme", "")] == [
        "q_have_truck_berger", "q_have_truck_bajrang", "q_have_truck_raydean", "q_have_truck", "q_have_truck"]
    for k in ("q_have_truck_berger", "q_have_truck_bajrang", "q_have_truck_raydean", "q_have_truck", "truck_no_fit"):
        assert k in T["voice"]
    said = LLM().speak("q_have_truck", "voice", weight=12, truck="open_body")
    assert "बारह टन" in said and "ओपन बॉडी" in said and "{" not in said
    assert "नौ टन यानी छह चक्के" in T["voice"]["q_have_truck_berger"] and "सत्रह से चालीस फ़ुट" in T["voice"]["q_have_truck_raydean"]


def test_the_md_says_the_size_is_checked():
    for company, must in (("Berger", "25 ton (12 wheel), 30 ton or 14 wheel"), ("Bajrang Wire", "10 to 40 ton"), ("Raydean", "17 to 40 feet")):
        companies.sync_standing(company)
        text = companies.md_path(company).read_text(encoding="utf-8")
        assert "Truck size is checked on the first call" in text and must in text


# ------------------------------------------------ the truck size of the load: asked in the form, the chat and before a call
import asyncio
from datetime import date

from truckmatch import api
from truckmatch.calls import CallQueue
from truckmatch.schemas import Load


@pytest.fixture(autouse=True)
def clean_api_state():
    stores = [api.co.deals, api.co.truck_busy, api._pending, api._chat_load, api._load_chat, api._draft]
    saved = [dict(x) for x in stores]
    outbox = list(api.co.outbox)
    yield
    for x, snap in zip(stores, saved):
        x.clear(); x.update(snap)
    api.co.outbox[:] = outbox


def _post(monkeypatch, phone, company, size="", text=""):
    monkeypatch.setattr(api, "company_choices", lambda p: ["Berger", "Raydean", "Bajrang Wire"])
    ck = api._ck(phone, "main")
    L = Load("LX-" + phone[-4:], "S1", "Ravi", phone, "pune", "chennai", 25, "open_body", date.today(), material="paint",
             company=company, truck_size=size)
    return ck, api._post_load(ck, L, text, "en", remind=False)


def test_the_sizes_a_company_offers_and_how_a_reply_is_read():
    assert companies.size_options("Berger") == ["9 ton", "18 ton", "25 ton", "30 ton", "12 wheel", "14 wheel"]
    assert companies.size_options("Acme") == [] and companies.size_note("Berger") == "9 ton (6 wheel), 18 ton (10 wheel), 25 ton (12 wheel) or 30 ton (14 wheel)"
    assert [companies.pick_size("Berger", t)[0] for t in ("2", "18 ton", "14 wheel", "12", "अठारह")] == [
        "18 ton", "18 ton", "14 wheel", "12 wheel", "18 ton"]
    assert companies.pick_size("Berger", "20 ton") == (None, True) and companies.pick_size("Berger", "hello") == (None, False)
    assert companies.pick_size("Raydean", "20")[0] == "20 feet" and companies.pick_size("Bajrang Wire", "30")[0] == "30 ton"
    assert companies.size_ok("Berger", "25 ton") and not companies.size_ok("Berger", "20 ton") and not companies.size_ok("Berger", "")
    assert companies.size_ok("Acme", "") and companies.size_ok("", "")


def test_a_size_in_the_posting_counts_only_when_it_is_a_truck_size():
    assert companies.size_in_request("need truck delhi to jaipur 25 ton paint") == ""          # that is the weight
    assert companies.size_in_request("need 25 ton truck lucknow kanpur 12 ton") == "25 ton"
    assert companies.size_in_request("14 wheel gaadi chahiye") == "14 wheel"
    assert companies.size_in_request("पच्चीस टन गाड़ी चाहिए") == "25 ton"


def test_the_owner_must_have_the_size_the_load_asks_for():
    v = companies.truck_verdict
    assert v("Berger", "25 ton hai", None, True, requested="25 ton") == "fits"
    assert v("Berger", "18 ton hai", None, True, requested="25 ton") == "nofit"       # allowed by Berger, but not this load's
    assert v("Berger", "हाँ", "accept", True, requested="25 ton") == "fits"
    assert v("Berger", "12 chakke", None, True, requested="25 ton") == "fits"           # a 12 wheeler is the 25 ton truck
    assert v("Berger", "10 chakke", None, True, requested="25 ton") == "nofit"          # a 10 wheeler is the 18 ton truck
    assert v("Berger", "10 chakke", None, True, requested="18 ton") == "fits"
    assert v("Berger", "6 wheel", None, True, requested="9 ton") == "fits"
    assert v("Berger", "25 ton", None, True, requested="12 wheel") == "fits" and v("Berger", "18 ton", None, True, requested="12 wheel") == "nofit"
    assert v("Berger", "14 chakke", None, True, requested="25 ton") == "nofit"          # about 30 t: a different truck from 25 ton


def test_the_call_question_names_the_loads_size():
    from truckmatch.llm import LLM
    said = LLM().speak("q_have_truck_size", "voice", size="25 ton", truck="open_body", ask="कितने")
    assert "पच्चीस टन की ओपन बॉडी गाड़ी" in said and "{" not in said
    assert "चौदह चक्के की" in LLM().speak("q_have_truck_size", "voice", size="14 wheel", truck="open_body", ask="कितने")
    assert "बीस फ़ुट की" in LLM().speak("q_have_truck_size", "voice", size="20 feet", truck="open_body", ask="कितने")


def test_a_load_for_berger_without_a_size_asks_for_one_and_holds_the_call(monkeypatch):
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)
    monkeypatch.setattr(api, "_tell", tell)
    monkeypatch.setattr(api, "call_queue", CallQueue())
    ck, deal = _post(monkeypatch, "+919811200001", "Berger")
    assert api.SIZE in api._pending[ck]["missing"] and deal.load.truck_size == ""
    assert any("Which truck size (ton) for this Berger load?" in m.text and "2. 18 ton" in m.text for m in api.co.outbox)
    asyncio.run(api._request_call(ck, "call 9876543210", "one"))
    assert len(api.call_queue) == 0 and "Before calling" in told[-1] and "Which truck size" in told[-1]
    for text, command in api._complete_pending(ck, "20 ton"):                 # a size Berger does not take: asked again
        asyncio.run(api._request_call(ck, text, command))
    assert deal.load.truck_size == "" and any("20 ton is not a truck size Berger takes" in m.text for m in api.co.outbox)
    for text, command in api._complete_pending(ck, "2") or []:               # "2" = 18 ton: too small for 25 ton of goods
        asyncio.run(api._request_call(ck, text, command))
    assert deal.load.truck_size == "" and "25 ton of goods cannot go on a 18 ton truck" in api.co.outbox[-1].text
    for text, command in api._complete_pending(ck, "3") or []:               # "3" = 25 ton: the held call goes now
        asyncio.run(api._request_call(ck, text, command))
    assert deal.load.truck_size == "25 ton" and ck not in api._pending
    q = api.call_queue.take()
    assert q["number"] == "+919876543210" and q["load"]["truck_size"] == "25 ton"


def test_ok_does_not_skip_the_truck_size_when_the_company_has_no_usual_one(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811200002", "Raydean")
    held = api._complete_pending(ck, "ok")
    assert held == [] and deal.load.truck_size == "" and api.SIZE in api._pending[ck]["missing"]


def test_a_size_given_in_the_form_or_the_posting_is_not_asked_again(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811200003", "Berger", size="25 ton")
    assert ck not in api._pending and deal.load.truck_size == "25 ton"
    ck, deal = _post(monkeypatch, "+919811200004", "Berger", text="need 14 wheel gaadi pune to chennai 25 ton paint")
    assert ck not in api._pending and deal.load.truck_size == "14 wheel"


def test_a_wrong_size_from_the_form_is_asked_again(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811200005", "Berger", size="20 ton")
    assert api.SIZE in api._pending[ck]["missing"] and deal.load.truck_size == ""
    assert any("20 ton is not a truck size Berger takes" in m.text for m in api.co.outbox)


def test_a_company_without_size_rules_is_not_asked(monkeypatch):
    monkeypatch.setattr(api, "company_choices", lambda p: ["Acme"])
    ck = api._ck("+919811200006", "main")
    L = Load("LX-0006", "S1", "Ravi", "+919811200006", "pune", "chennai", 25, "open_body", date.today(), material="paint", company="Acme")
    api._post_load(ck, L, "", "en", remind=False)
    assert ck not in api._pending


def test_the_size_can_be_changed_by_typing_it_in_the_chat(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811200007", "Berger", size="25 ton")
    assert api._complete_pending(ck, "make it 14 wheel") == []
    assert deal.load.truck_size == "14 wheel"
    api._complete_pending(ck, "20 feet gaadi")
    assert deal.load.truck_size == "14 wheel"                                   # not a size Berger takes: unchanged


def test_the_form_sends_a_truck_size_and_me_lists_each_companys_sizes():
    rec, problems = api._form_load({"from": "Pune", "to": "Chennai", "weight": "25", "company": "Berger", "truck_size": " 25  ton "}, "Ravi")
    assert problems is None and rec.truck_size == "25 ton"
    assert "truck size 25 ton" in api._form_line({"from": "Pune", "to": "Chennai", "weight": "25", "truck_size": "25 ton"})
    user = api._with_company_info({"phone": "+919800000099"})
    assert user["company_sizes"]["Berger"]["options"][0] == "9 ton" and "Acme" not in user["company_sizes"]
    assert user["company_sizes"]["Raydean"]["note"] == "17 to 40 feet"


def test_wheels_and_tonnes_are_matched_as_on_indian_trucks():
    assert companies.WHEEL_TONNES == {6: 9, 10: 18, 12: 25, 14: 30}
    assert companies.size_options("Raydean") == ["17 feet", "19 feet", "20 feet", "22 feet", "24 feet", "32 feet", "40 feet"]
    assert companies.pick_size("Berger", "10") == ("10 wheel", True) and companies.pick_size("Berger", "6 wheel")[0] == "6 wheel"
    assert companies.size_ok("Berger", "6 wheel") and companies.size_ok("Berger", "14 wheel") and not companies.size_ok("Berger", "16 wheel")
    md = companies.ensure_md("Berger").read_text(encoding="utf-8")
    assert "a 14 wheel is accepted as a normal Berger truck and does not" in md and "6 wheel = 9 ton" in md


def test_every_company_gets_the_same_three_boxes_narrowed_by_its_rule():
    g = companies.size_groups("Berger")
    assert g["ton"] == ["9 ton", "18 ton", "25 ton", "30 ton"] and g["wheel"] == ["6 wheel", "10 wheel", "12 wheel", "14 wheel"]
    assert g["need"] == ["ton", "wheel"] and g["feet"] == companies.GENERIC_SIZES["feet"]
    b, r, a = companies.size_groups("Bajrang Wire"), companies.size_groups("Raydean"), companies.size_groups("Acme")
    assert b["ton"][0] == "10 ton" and b["need"] == ["ton"] and "6 wheel" not in b["wheel"] and b["feet"]
    assert r["feet"][0] == "17 feet" and r["need"] == ["feet"] and r["ton"] == companies.GENERIC_SIZES["ton"]
    assert a["need"] == [] and a["ton"] and a["wheel"] and a["feet"]                     # no rule: all optional, usual lists
    assert g["links"]["25 ton"] == "12 wheel" and g["links"]["12 wheel"] == "25 ton" and g["links"]["10 wheel"] == "18 ton"
    sizes = api._with_company_info({"phone": "+919800000098"})["company_sizes"]
    assert sizes["Berger"]["groups"]["links"]["10 wheel"] == "18 ton"


def test_ton_and_wheels_that_are_not_the_same_truck_are_refused():
    assert companies.pair_mismatch("25 ton", "10 wheel") and not companies.pair_mismatch("25 ton", "12 wheel")
    assert not companies.pair_mismatch("20 ton", "10 wheel") and not companies.pair_mismatch("25 ton", "")
    f = {"from": "Pune", "to": "Chennai", "weight": "25", "company": "Berger", "truck_ton": "25 ton", "truck_wheels": "10 wheel"}
    rec, _ = api._form_load(f, "Ravi")
    assert rec.truck_size == "25 ton" and rec.truck_wheels == ""                          # the ton one is kept
    rec, _ = api._form_load({**f, "truck_wheels": "12 wheel", "truck_feet": "20 feet"}, "Ravi")
    assert (rec.truck_size, rec.truck_wheels, rec.truck_feet) == ("25 ton", "12 wheel", "20 feet")
    assert companies.requested_size(rec) == "25 ton, 12 wheel, 20 feet"
    assert "truck size 25 ton, 12 wheel" in api._form_line({**f, "truck_wheels": "12 wheel"})


def test_the_rule_decides_which_box_the_size_is_checked_on():
    rec, _ = api._form_load({"from": "Pune", "to": "Chennai", "weight": "12", "company": "Raydean", "truck_ton": "25 ton", "truck_feet": "20 feet"}, "R")
    assert rec.truck_size == "20 feet" and rec.truck_wheels == "" and rec.truck_feet == ""        # feet is Raydean's box
    rec, _ = api._form_load({"from": "Pune", "to": "Chennai", "weight": "12", "company": "Berger", "truck_wheels": "14 wheel"}, "R")
    assert rec.truck_size == "14 wheel"                                                       # a 14 wheeler has no ton figure
    rec, _ = api._form_load({"from": "Pune", "to": "Chennai", "weight": "12", "company": "Acme", "truck_wheels": "12 wheel"}, "R")
    assert rec.truck_size == "12 wheel"


def test_the_owner_must_carry_the_material_whatever_the_company():
    v = companies.truck_verdict
    assert v("Acme", "आठ टन", None, True, weight=12) == "nofit" and v("Acme", "15 टन की है", None, True, weight=12) == "fits"
    assert v("Acme", "6 wheel", None, True, weight=12) == "nofit" and v("Acme", "12 chakke", None, True, weight=12) == "fits"
    assert v("Berger", "9 ton", None, True, weight=25) == "nofit" and v("Berger", "25 ton", None, True, weight=25) == "fits"
    assert v("Berger", "25 ton, 12 wheel", None, True, requested="25 ton, 12 wheel", weight=25) == "fits"
    assert v("Berger", "10 wheel", None, True, requested="25 ton, 12 wheel", weight=25) == "nofit"


def test_the_call_asks_the_owner_how_many_ton_and_wheels_then_tells_the_material():
    from truckmatch.llm import LLM
    ask = LLM().speak("q_have_truck_size", "voice", size="25 ton, 12 wheel", truck="open_body", ask="कितने टन और कितने चक्के")
    assert "पच्चीस टन और बारह चक्के की ओपन बॉडी गाड़ी चाहिए" in ask and "आपकी गाड़ी कितने टन और कितने चक्के की है?" in ask
    assert "कितने टन" in LLM().speak("q_have_truck", "voice", weight=12, truck="open_body")
    tell = LLM().speak("truck_ok_tell", "voice", material="paint and putty", weight=25)
    assert "पेंट और पुट्टी" in tell and "पच्चीस टन" in tell and "{" not in tell
    assert "बीस फ़ुट" in LLM().speak("q_truck_req", "voice", size="20 feet", truck="open_body", weight=12, open_q="")


def test_the_selected_sizes_are_in_the_chat_and_the_call():
    from truckmatch.calls import build_deal
    from truckmatch.chat_answer import answer
    rec, _ = api._form_load({"from": "Pune", "to": "Chennai", "weight": "25", "company": "Berger", "truck_ton": "25 ton",
                             "truck_wheels": "12 wheel", "goods": "paint and putty"}, "Ravi")
    rec.phone = "+919800000077"
    deal = api._post_load("+919800000077#t1", rec, "Form: Pune → Chennai", "en", remind=False)
    assert any("Truck size for this load: 25 ton, 12 wheel" in e["text"] for e in deal.log)           # shown in the chat
    assert "25 ton, 12 wheel" in answer(api.co, "+919800000077", "what is the truck size", load_ids=[rec.load_id])
    assert deal.load.to_dict()["truck_wheels"] == "12 wheel"
    call, _ = build_deal(deal.load.to_dict(), "+919811111111", "Owner", "", "call")                  # the call gets both sizes
    assert companies.requested_size(next(iter(call.deals.values())).load) == "25 ton, 12 wheel"


def test_a_30_ton_truck_is_taken_and_the_load_providers_chat_is_told_with_the_phone_number():
    assert companies.size_ok("Berger", "30 ton") and companies.truck_verdict("Berger", "30 ton hai", None, True, weight=25) == "fits"
    L = Load("LB30", "S1", "Ravi", "+919800000055", "pune", "chennai", 25, "open_body", date.today(), company="Berger")
    note = companies.big_truck_note(L, "+919811122233", 30)
    assert "30 ton truck" in note and "+919811122233" in note and "Pune → Chennai" in note and "field executive team is updated" in note


def test_the_call_result_tells_the_chat_about_a_30_ton_truck(monkeypatch):
    import asyncio
    sent = []

    async def fake_tell(phone, text, chat="main"):
        sent.append(text)
    monkeypatch.setattr(api, "_tell", fake_tell)
    monkeypatch.setattr(companies, "ALERTS", Path(tempfile.mkdtemp()) / "alerts.jsonl")
    q = CallQueue()
    monkeypatch.setattr(api, "call_queue", q)
    L = Load("LB31", "S1", "Ravi", "+919800000056", "pune", "chennai", 25, "open_body", date.today(), company="Berger")
    q.put([{"number": "+919811122233", "load": L.to_dict()}], "+919800000056#t1")
    q.take()
    asyncio.run(api.call_result(api.CallResult(number="+919811122233", result="declined", big_truck=30)))
    assert any("30 ton truck" in t and "+919811122233" in t and "field executive team is updated" in t for t in sent)


def test_bajrang_wire_goods_are_not_preset_so_a_post_without_goods_is_asked_before_the_call(monkeypatch):
    assert "goods" not in companies.form_defaults("Bajrang Wire")                # not always wire: nothing is filled in
    monkeypatch.setattr(api, "company_choices", lambda p: ["Berger", "Raydean", "Bajrang Wire"])
    ck = api._ck("+919811200077", "main")
    L = Load("LB-WIRE", "S1", "Ravi", "+919811200077", "pune", "chennai", 25, "open_body", date.today(), company="Bajrang Wire", truck_size="25 ton")
    deal = api._post_load(ck, L, "Pune to Chennai 25 ton open body today", "en")
    assert "goods missing" in api._pending[ck]["missing"]                        # asked again before any call
    assert api._pending[ck]["load_id"] == deal.load.load_id


def test_berger_has_a_usual_truck_size_and_yes_uses_it_so_the_call_goes(monkeypatch):
    assert companies.default_size("Berger") == "25 ton" and companies.default_size("Raydean") == "" and companies.default_size("Acme") == ""
    assert companies.form_defaults("Berger")["truck_ton"] == "25 ton" and "truck_ton" not in companies.form_defaults("Raydean")
    assert api._with_company_info({"phone": "+919800000091"})["company_defaults"]["Berger"]["truck_ton"] == "25 ton"
    ck, deal = _post(monkeypatch, "+919811200091", "Berger", size="")
    assert "The usual is 25 ton: reply yes to use it" in api._pending[ck]["size_ask"]
    held = api._complete_pending(ck, "yes")                                   # "yes": the usual size, nothing else to say
    assert deal.load.truck_size == "25 ton" and ck not in api._pending and held == []
    assert any("Truck size: 25 ton (the usual for Berger)" in m.text for m in api.co.outbox)


def test_ton_is_required_when_the_company_has_no_usual_size(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811200092", "Raydean", size="")
    assert "Which truck size (feet)" in api._pending[ck]["size_ask"] and "usual" not in api._pending[ck]["size_ask"]
    api._complete_pending(ck, "ok")                                           # "ok" cannot skip it: still asked
    assert deal.load.truck_size == "" and api._pending[ck]["missing"] == [api.SIZE]


def test_a_size_reply_that_also_names_the_goods_keeps_both_and_not_the_size_as_the_weight(monkeypatch):
    # the chat: "sandila to kanpur", "12", company Berger, then "25 ton , paint"
    ck, deal = _post(monkeypatch, "+919811200093", "Berger", size="")
    deal.load.weight_tonnes, deal.load.material = 12, "general"
    api._pending[ck] = {"load_id": deal.load.load_id, "missing": ["truck type missing", "date missing", "goods missing", api.SIZE],
                        "held": [], "size_ask": api._pending[ck]["size_ask"]}
    api._complete_pending(ck, "25 ton , paint")
    L = api.co.deals[deal.load.load_id].load
    assert L.truck_size == "25 ton" and L.weight_tonnes == 12                  # the 25 ton is the truck, not the weight
    assert "paint" in L.material.lower()                                       # the goods in the same reply were taken
    assert "goods missing" not in api._pending[ck]["missing"] and api.SIZE not in api._pending[ck]["missing"]


def test_the_reminder_names_the_companys_usual_goods(monkeypatch):
    note = api._missing_note(["truck type missing", "date missing", "goods missing"], company="Berger")
    assert "goods (paint and putty will be used)" in note and "our team shares" not in note
    assert "goods (the agent will tell owners that our team shares them)" in api._missing_note(["goods missing"], company="Raydean")
    assert "our team shares" in api._said(["goods missing"])                      # no company yet: the general line


def test_goods_sent_while_the_size_is_still_asked_are_added_and_the_size_asked_again(monkeypatch):
    monkeypatch.setattr(api, "company_choices", lambda p: ["Berger", "Raydean", "Bajrang Wire"])
    ck = api._ck("+919800000077", "main")
    L = Load("LX-0077", "S1", "Ravi", "+919800000077", "mumbai", "delhi", 12, "container", date.today(), company="Berger")
    api._post_load(ck, L, "", "en", remind=False)
    api.co.outbox.clear()
    assert api._complete_pending(ck, "paint") == []                   # was a crash (KeyError: truck size missing)
    said = " ".join(m.text for m in api.co.outbox)
    assert "Added: paint." in said and "Which truck size" in said
    assert api.co.deals["LX-0077"].load.material == "paint"


def test_a_rate_question_is_not_feedback():
    from truckmatch.ingest import parse_feedback
    assert parse_feedback("kitna rate hai?") is None and parse_feedback("what is the rate") is None
    assert parse_feedback("driver was very good, 5 stars")[0] == 5 and parse_feedback("rate 4 stars?")[0] == 4
