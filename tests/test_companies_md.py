import json
from datetime import date

import pytest

from truckmatch import api, companies
from truckmatch.schemas import Load


@pytest.fixture(autouse=True)
def tmp_docs(tmp_path, monkeypatch):
    """Nothing here may write into the real docs/companies or logs."""
    monkeypatch.setattr(companies, "DOCS", tmp_path / "companies")
    monkeypatch.setattr(companies, "ALERTS", tmp_path / "alerts.jsonl")
    stores = [api.co.deals, api.co.truck_busy, api._pending, api._chat_load, api._load_chat, api._draft]
    saved, outbox = [dict(x) for x in stores], list(api.co.outbox)
    yield
    for x, snap in zip(stores, saved):
        x.clear(); x.update(snap)
    api.co.outbox[:] = outbox


def _load(company="Berger", **kw):
    d = dict(load_id="LB-1", shipper_id="S1", shipper_name="Ravi", phone="+919800000001", origin="pune",
             destination="chennai", weight_tonnes=12, truck_type="open_body", pickup_date=date(2026, 12, 30),
             material="general", company=company)
    return Load(**{**d, **kw})


def test_berger_requirements_are_the_ones_in_the_brief():
    r = companies.rules("Berger")
    assert r["goods"] == "paint and putty" and r["truck_type"] == "open_body"
    assert r["numbers"]["labour"] == 200 and r["alert_tonnes"] == [30]
    assert companies.rules("Acme") == {} and companies.rules("") == {}


def test_radian_requirements_are_the_ones_in_the_brief():
    r = companies.rules("Raydean")
    assert r["truck_type"] == "open_body" and r["numbers"] == {"halting": 1500, "hours": 24}
    text = companies.ensure_md("Raydean").read_text(encoding="utf-8")
    for must in ("open daala, half or full body, 17 to 40 feet", "No munshiyana", "2 to 4 days", "₹1500",
                 "entry office", "Bilty", "need open daala half or full body", "rolling radius"):
        assert must in text, must


def test_radian_questions_get_radians_own_spoken_answers():
    assert companies.voice_key("Raydean", "truck", "") == "q_truck_radian"
    assert companies.voice_key("Raydean", "other_detail", "मुंशियाना लगेगा क्या") == "q_munshiyana"
    assert companies.voice_key("Raydean", "other_detail", "halting kitna milega") == "q_halting"
    assert companies.voice_key("Raydean", "other_detail", "टोल किसका") is None            # the usual answer
    assert companies.voice_key("Raydean", "other_detail", "हमाली अनलोडिंग कौन करेगा") == "q_loading_radian"   # all done by the plant
    assert companies.voice_key("Raydean", "other_detail", "सेफ़्टी शूज़ चाहिए क्या") == "q_safety_radian"
    assert companies.voice_key("Raydean", "other_detail", "loading unloading kitne din lagenge") == "q_load_days_radian"
    assert companies.voice_key("Berger", "other_detail", "हमाली") == "q_labour"
    assert companies.voice_key("Berger", "other_detail", "मुंशियाना") is None
    assert companies.voice_key("", "truck", "") is None and companies.voice_key("Raydean", "weight", "") is None
    assert companies.spoken_numbers("Raydean") == {"halting": "एक हज़ार पाँच सौ", "hours": "चौबीस"}


def test_bajrang_wire_requirements_are_the_ones_in_the_brief():
    assert companies.rules("Bajrang Wire")["numbers"] == {"halting": 1500, "hours": 24} and companies.slug("Bajrang Wire") == "bajrang-wire"
    text = companies.ensure_md("Bajrang Wire").read_text(encoding="utf-8")
    for must in ("open body, 10 to 40 ton", "1 to 2 days", "₹1500", "Bajrang wires", "1500 haulting", "₹1500 per day after 24 hours"):
        assert must in text, must
    assert companies.md_path("Bajrang Wire").name == "bajrang-wire.md"


def test_bajrang_wire_questions_get_its_own_answers_and_nothing_more():
    k = lambda intent, text="": companies.voice_key("Bajrang Wire", intent, text)
    assert k("truck") == "q_truck_bajrang" and k("truck_size") == "q_truck_bajrang"
    assert k("other_detail", "हॉल्टिंग कितना मिलेगा") == "q_halting_bajrang"
    assert k("other_detail", "लोडिंग अनलोडिंग में कितने दिन लगेंगे") == "q_load_days_bajrang"
    assert k("other_detail", "unloading kitna time lagega") == "q_load_days_bajrang"
    assert k("other_detail", "अनलोडिंग कौन करेगा") is None             # who does it: not in the brief
    assert k("other_detail", "लोडिंग का कितना लगेगा") is None           # what it costs: not in the brief
    assert k("other_detail", "टोल किसका") is None
    assert companies.voice_key("Raydean", "other_detail", "अनलोडिंग में कितना टाइम लगेगा") == "q_load_days_radian"
    assert companies.voice_key("Raydean", "truck_size", "") is None     # Raydean's size is in feet: the usual answer


def test_the_bajrang_lines_fill_and_say_only_what_the_brief_says():
    from truckmatch.llm import T
    n = companies.spoken_numbers("Bajrang Wire")
    assert "दस से चालीस टन" in T["voice"]["q_truck_bajrang"]
    assert "एक से दो दिन" in T["voice"]["q_load_days_bajrang"]
    halt = T["voice"]["q_halting_bajrang"].format(open_q="", **n)
    assert "चौबीस घंटे के बाद हॉल्टिंग मिलेगा" in halt and "हमारा एजेंट कॉल करके बताएगा" in halt
    assert "रुपये" not in halt and "पाँच सौ" not in halt                  # no amount is said on a call


def test_the_spoken_lines_exist_and_fill():
    from truckmatch.llm import T
    n = companies.spoken_numbers("Raydean")
    assert "{open_q}" in T["voice"]["q_halting"]
    line = T["voice"]["q_halting"].format(open_q="", **n)
    assert "पहले चौबीस घंटे का कोई हॉल्टिंग नहीं" in line and "दो से चार दिन" in line
    assert "रुपये" not in line and "हमारा एजेंट कॉल करके बताएगा" in line   # no amount is said on a call
    assert "रुपये" not in T["voice"]["q_labour"].format(open_q="", labour="दो सौ")
    assert "सब कुछ प्लांट ख़ुद करता है" in T["voice"]["q_loading_radian"] and "ज़रूरत नहीं" in T["voice"]["q_safety_radian"]
    assert T["voice"]["q_munshiyana"].startswith("मुंशियाना नहीं लगेगा")
    assert "सत्रह से चालीस" in T["voice"]["q_truck_radian"]


def test_munshiyana_is_a_question_the_agent_hears():
    from truckmatch.owner_queries import call_intent
    for t in ("मुंशियाना लगेगा क्या", "munshiyana kitna lagega", "मुंशी का कितना"):
        assert call_intent(t) == "other_detail", t


def test_rewriting_the_standing_part_keeps_the_load_log():
    class D:
        load = _load(company="Raydean", load_id="LR-1")
    companies.log_load(D)
    companies.sync_standing("Raydean")
    text = companies.md_path("Raydean").read_text(encoding="utf-8")
    assert "| LR-1 |" in text and text.count("## Load requirements log") == 1 and "No munshiyana" in text


def test_each_company_gets_its_own_md_with_the_standing_requirements():
    p = companies.ensure_md("Berger")
    text = p.read_text(encoding="utf-8")
    assert p.name == "berger.md" and "paint and putty" in text and "₹200 per ton" in text and "every 6 months" in text
    assert "No standing requirements recorded yet" in companies.ensure_md("Acme").read_text(encoding="utf-8")
    assert companies.md_path("Bajrang Wire").name == "bajrang-wire.md"


def test_a_posted_load_is_written_once_as_a_row():
    class D:
        load = _load()
    assert companies.log_load(D) is True and companies.log_load(D) is False
    text = companies.md_path("Berger").read_text(encoding="utf-8")
    assert text.count("| LB-1 |") == 1 and "Pune → Chennai" in text and "12 t" in text and "open body" in text
    D.load = _load(company="", load_id="LB-2")
    assert companies.log_load(D) is False                              # no company: nothing to record


def test_berger_goods_default_to_paint_and_putty_but_a_given_one_stays():
    assert companies.apply_defaults(_load().to_dict())["material"] == "paint and putty"
    assert companies.apply_defaults(_load(material="steel").to_dict())["material"] == "steel"
    assert companies.apply_defaults(_load(company="Raydean").to_dict())["material"] == "general"


def test_loading_unloading_questions_are_told_apart_from_toll():
    assert companies.labour_per_ton("Berger") == 200 and companies.labour_per_ton("Raydean") is None
    assert companies.asks_labour("हमाली अनलोडिंग कौन देगा") and companies.asks_labour("unloading ka kharcha?")
    assert not companies.asks_labour("टोल किसका") and not companies.asks_labour("बिल्टी कौन बनाएगा")


@pytest.mark.parametrize("said", ["30 ton ki gaadi hai", "मेरे पास तीस टन की गाड़ी है", "thirty tonne truck", "30mtn", "३० टन"])
def test_a_30_ton_truck_is_recorded_for_the_field_team(said):
    assert companies.mentioned_tonnes("Berger", said) == 30


@pytest.mark.parametrize("said", ["25 ton hai", "300 ton", "130 ton", "30 rupees", "30 kilometre door", "2.30 ton"])
def test_other_sizes_and_numbers_are_not(said):
    assert companies.mentioned_tonnes("Berger", said) is None


def test_alert_is_written_once_per_owner_and_only_for_a_company_that_wants_it():
    L = _load()
    assert companies.alert_if_big_truck(L, "+919811111111", "30 ton gaadi hai", "call")
    assert not companies.alert_if_big_truck(L, "+919811111111", "haan 30 ton hi hai", "call")       # same owner, same load
    assert companies.alert_if_big_truck(L, "+919822222222", "30 ton", "chat")                        # another owner
    rows = [json.loads(x) for x in companies.ALERTS.read_text(encoding="utf-8").splitlines()]
    assert [r["source"] for r in rows] == ["call", "chat"] and rows[0]["company"] == "Berger" and rows[0]["tonnes"] == 30
    assert not companies.alert_if_big_truck(_load(company="Raydean"), "+919833333333", "30 ton", "call")


def test_posting_a_load_for_a_company_records_it_in_that_companys_md(monkeypatch):
    monkeypatch.setattr(api, "company_choices", lambda p: ["Berger", "Raydean"])
    ck = api._ck("+919811100099", "main")
    L = _load(load_id="LB-9", phone="+919811100099")
    L.company = "Raydean"
    api._post_load(ck, L, "", "en", remind=False)
    assert "| LB-9 |" in companies.md_path("Raydean").read_text(encoding="utf-8")
    assert not companies.md_path("Berger").exists()


def test_choosing_the_company_in_chat_records_the_load(monkeypatch):
    monkeypatch.setattr(api, "company_choices", lambda p: ["Berger", "Raydean", "Bajrang Wire"])
    ck = api._ck("+919811100098", "main")
    api._post_load(ck, _load(load_id="LB-8", phone="+919811100098", company=""), "", "en", remind=False)
    assert not companies.md_path("Berger").exists()                    # not asked yet, nothing recorded
    api._complete_pending(ck, "1")
    assert "| LB-8 |" in companies.md_path("Berger").read_text(encoding="utf-8")


def test_a_30_ton_truck_named_in_chat_by_a_truck_owner_is_recorded(monkeypatch):
    monkeypatch.setattr(api, "company_choices", lambda p: ["Berger"])
    ck = api._ck("+919811100097", "main")
    deal = api._post_load(ck, _load(load_id="LB-7", phone="+919811100097"), "", "en", remind=False)
    owner = "+919844444444"
    t = type("T", (), {"phone": owner})()
    monkeypatch.setitem(api.co.trucks, "TX1", t)
    monkeypatch.setitem(api.co.truck_busy, "TX1", deal.load.load_id)
    monkeypatch.setattr(api.co, "carrier_reply", lambda tid, text: None)
    api._inbound(api._ck(owner, "main"), "mere paas 30 ton ka truck hai")
    assert json.loads(companies.ALERTS.read_text(encoding="utf-8").splitlines()[0])["truck_owner_phone"] == owner
