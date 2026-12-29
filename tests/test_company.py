import sqlite3
from datetime import date

import pytest

from truckmatch import api, users
from truckmatch.llm import LLM, company_by
from truckmatch.schemas import Load


@pytest.fixture(autouse=True)
def clean_api_state():
    """These tests post loads into the shared in-memory API: put it back as it was, other tests count the deals."""
    stores = [api.co.deals, api.co.truck_busy, api._pending, api._chat_load, api._load_chat, api._draft]
    saved = [dict(x) for x in stores]
    outbox = list(api.co.outbox)
    yield
    for x, snap in zip(stores, saved):
        x.clear(); x.update(snap)
    api.co.outbox[:] = outbox


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(users, "DB_PATH", tmp_path / "users.db")
    return tmp_path / "users.db"


def test_three_companies_are_stored_and_listed(db):
    r = users.register("+919800000001", "Ravi", "load_provider", "Apex Ltd", "Apex Exports", " Apex  Paints ")
    assert (r["company"], r["company2"], r["company3"]) == ("Apex Ltd", "Apex Exports", "Apex Paints")
    assert users.company_options("+919800000001") == ["Apex Ltd", "Apex Exports", "Apex Paints"]
    assert users.authenticate(r["token"])["company3"] == "Apex Paints"
    assert users.company_options("+919800000009") == []


def test_blank_and_repeated_companies_are_dropped(db):
    users.register("+919800000002", "Sam", "load_provider", "Apex", "apex", "")
    assert users.company_options("+919800000002") == ["Apex"]


def test_an_old_database_gets_the_new_columns(db):
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE users (phone TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL, company TEXT DEFAULT '',"
              " registered_at TEXT NOT NULL, token TEXT NOT NULL UNIQUE)")
    c.execute("INSERT INTO users VALUES ('+919800000003','Old','load_provider','Old Co','2026-01-01T00:00:00','tok')")
    c.commit(); c.close()
    assert users.company_options("+919800000003") == ["Old Co"]
    users.register("+919800000004", "New", "load_provider", "A", "B", "C")
    assert users.company_options("+919800000004") == ["A", "B", "C"]


def test_the_call_names_the_company_only_when_there_is_one():
    llm = LLM()
    kw = dict(name="Ramesh", vehicle="MH12", origin="Pune", dest="Chennai", weight=12, material="paint",
              date="25 Dec", price=48000, terms="advance")
    voice = llm.speak("carrier_offer", "voice", company="Apex Ltd", **kw)
    assert "Apex Ltd" not in voice and "तरफ़ से" not in voice and "{" not in voice   # the company is not named on a call
    assert "तरफ़ से" not in llm.speak("carrier_offer", "voice", **kw)
    assert "for Apex Ltd" in llm.speak("carrier_offer", "en", company="Apex Ltd", **kw)
    assert "(Apex Ltd ka)" in llm.speak("carrier_offer", "hinglish", company="Apex Ltd", **kw)
    assert company_by("voice", "  ") == "" and company_by("voice", "Apex Ltd") == ""


def test_who_is_calling_names_the_company():
    from truckmatch.llm import T
    assert "{by}" in T["voice"]["q_who"] and "{by}" in T["voice"]["q_machine"]


OPTIONS = ["Apex Ltd", "Apex Exports", "Zed Paints"]


def test_pick_company():
    assert api._pick_company(OPTIONS, "2") == "Apex Exports"
    assert api._pick_company(OPTIONS, "number 3.") == "Zed Paints"
    assert api._pick_company(OPTIONS, "zed paints") == "Zed Paints"
    assert api._pick_company(OPTIONS, "for Apex Exports please") == "Apex Exports"
    assert api._pick_company(OPTIONS, "4") is None
    assert api._pick_company(OPTIONS, "ok") is None
    assert api._pick_company(OPTIONS, "apex") is None              # two companies start with it: not a clear pick


def _load(phone):
    return Load("LX-" + phone[-4:], "S1", "Ravi", phone, "pune", "chennai", 12, "container", date.today(),
                material="paint")


def _post(monkeypatch, phone, options, company=""):
    monkeypatch.setattr(api, "company_choices", lambda p: options)
    ck = api._ck(phone, "main")
    L = _load(phone)
    L.company = company
    deal = api._post_load(ck, L, "", "en", remind=False)
    return ck, deal


def test_one_company_is_used_without_asking(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811100001", ["Apex Ltd"])
    assert deal.load.company == "Apex Ltd" and ck not in api._pending


def test_no_company_registered_nothing_asked(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811100002", [])
    assert deal.load.company == "" and ck not in api._pending


def test_two_or_three_companies_are_asked_and_ok_does_not_skip_it(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811100003", OPTIONS)
    assert api.COMPANY in api._pending[ck]["missing"]
    assert "Which company is this load for?" in deal.log[-1]["text"] and "2. Apex Exports" in deal.log[-1]["text"]
    api._pending[ck]["held"].append(("call 9876543210", "one"))      # a call asked for before the answer
    assert api._complete_pending(ck, "ok") == []                     # "ok" cannot skip it: nothing is released
    assert api.COMPANY in api._pending[ck]["missing"]
    held = api._complete_pending(ck, "2")
    assert held == [("call 9876543210", "one")]                      # now the held call may go
    assert deal.load.company == "Apex Exports" and ck not in api._pending


def test_company_chosen_in_the_form_is_not_asked_again(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811100004", OPTIONS, company="Zed Paints")
    assert deal.load.company == "Zed Paints" and ck not in api._pending


def test_a_company_the_user_never_registered_is_refused(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811100005", OPTIONS, company="Fake Co")
    assert deal.load.company == "" and api.COMPANY in api._pending[ck]["missing"]


def test_form_carries_the_company():
    rec, problems = api._form_load({"from": "Pune", "to": "Chennai", "weight": "12", "company": " Apex  Ltd "}, "Ravi")
    assert problems is None and rec.company == "Apex Ltd"
    assert "company Apex Ltd" in api._form_line({"from": "Pune", "to": "Chennai", "weight": "12", "company": "Apex Ltd"})


def test_a_call_waits_for_the_company_and_then_carries_it(monkeypatch):
    """call <number> before the company is chosen: nothing is queued, the question is asked, the call is held.
    After the answer the held call is queued with the company on its load (private queue: no real dialer sees it)."""
    import asyncio
    from truckmatch.calls import CallQueue
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)

    monkeypatch.setattr(api, "_tell", tell)
    monkeypatch.setattr(api, "call_queue", CallQueue())
    ck, deal = _post(monkeypatch, "+919811100006", OPTIONS)

    asyncio.run(api._request_call(ck, "call 9876543210", "one"))
    assert len(api.call_queue) == 0                                    # nothing waits to be dialled
    assert "Before calling" in told[-1] and "Which company is this load for?" in told[-1]
    assert [t for t, _ in api._pending[ck]["held"]] == ["call 9876543210"]

    for text, command in api._complete_pending(ck, "3"):               # the answer releases the held call
        asyncio.run(api._request_call(ck, text, command))
    assert len(api.call_queue) == 1
    queued = api.call_queue.take()
    assert queued["number"] == "+919876543210" and queued["load"]["company"] == "Zed Paints"


def test_a_load_posted_before_the_companies_were_added_is_asked_at_the_call(monkeypatch):
    import asyncio
    from truckmatch.calls import CallQueue
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)

    monkeypatch.setattr(api, "_tell", tell)
    monkeypatch.setattr(api, "call_queue", CallQueue())
    ck, deal = _post(monkeypatch, "+919811100007", [])             # no companies yet: nothing asked
    assert ck not in api._pending
    monkeypatch.setattr(api, "company_choices", lambda p: OPTIONS)  # the user adds three companies later
    asyncio.run(api._request_call(ck, "call 9876543210", "one"))
    assert len(api.call_queue) == 0 and "Which company is this load for?" in told[-1]
    for text, command in api._complete_pending(ck, "1"):
        asyncio.run(api._request_call(ck, text, command))
    assert api.call_queue.take()["load"]["company"] == "Apex Ltd"


def test_companies_can_be_saved_for_an_existing_user(db, monkeypatch):
    from fastapi.testclient import TestClient
    r = users.register("+919800000020", "Aman", "load_provider")           # registered with no company
    c = TestClient(api.app)
    h = {"authorization": r["token"]}
    out = c.put("/me/companies", headers=h, json={"company": "Apex Ltd", "company2": "apex ltd", "company3": " Zed  Paints "})
    assert out.status_code == 200 and (out.json()["company"], out.json()["company2"], out.json()["company3"]) == ("Apex Ltd", "Zed Paints", "")
    assert users.company_options("+919800000020") == ["Apex Ltd", "Zed Paints"]
    assert c.put("/me/companies", json={"company": "X"}).status_code == 401
    v = users.register("+919800000021", "Truck", "vehicle_provider")
    assert c.put("/me/companies", headers={"authorization": v["token"]}, json={"company": "X"}).status_code == 400


def test_berger_is_the_default_company_and_comes_first(db, monkeypatch):
    monkeypatch.setattr(users, "DEFAULT_COMPANIES", ["Berger"])
    assert users.company_choices("+919800000030") == ["Berger"]                      # nothing registered
    users.register("+919800000031", "Aman", "load_provider", "Aman Traders")
    assert users.company_choices("+919800000031") == ["Berger", "Aman Traders"]
    users.register("+919800000032", "Bo", "load_provider", "berger")                  # already there, any case
    assert users.company_choices("+919800000032") == ["Berger"]
    monkeypatch.setattr(users, "DEFAULT_COMPANIES", [])
    assert users.company_choices("+919800000030") == []                              # default switched off


def test_with_only_the_default_every_load_is_berger_and_nothing_is_asked(monkeypatch):
    ck, deal = _post(monkeypatch, "+919811100010", ["Berger"])
    assert deal.load.company == "Berger" and api.COMPANY not in api._pending.get(ck, {}).get("missing", [])     # the size is asked, not the company
    assert api._title(ck).endswith("· Berger")                                        # the chat shows its company


def test_the_chat_is_for_one_company_only(monkeypatch):
    monkeypatch.setattr(api, "company_choices", lambda p: ["Berger", "Aman Traders"])
    ck = api._ck("+919811100011", "main")
    first = _load("+919811100011")
    first.company = "Aman Traders"
    assert not isinstance(api._post_load(ck, first, "", "en", remind=False), str)
    second = Load("LY-1", "S1", "Ravi", "+919811100011", "lucknow", "kanpur", 10, "container", date.today())
    second.company = "Berger"                                       # another company in the same chat: refused
    said = api._post_load(ck, second, "", "en", remind=False)
    assert isinstance(said, str) and "This chat is for Aman Traders loads only" in said
    third = Load("LY-2", "S1", "Ravi", "+919811100011", "lucknow", "kanpur", 10, "container", date.today())
    deal = api._post_load(ck, third, "", "en", remind=False)         # no company said: it is the chat's company
    assert not isinstance(deal, str) and deal.load.company == "Aman Traders"


def test_me_tells_the_app_the_default_company(db):
    from fastapi.testclient import TestClient
    r = users.register("+919800000033", "Aman", "load_provider")
    assert TestClient(api.app).get("/me", headers={"authorization": r["token"]}).json()["default_company"] == users.DEFAULT_COMPANY


def test_radian_and_bajrang_wire_are_built_in_next_to_berger(db):
    assert users.DEFAULT_COMPANIES == ["Berger", "Raydean", "Bajrang Wire"] and users.DEFAULT_COMPANY == "Berger"
    assert users.company_choices("+919800000040") == ["Berger", "Raydean", "Bajrang Wire"]
    users.register("+919800000041", "Aman", "load_provider", "Aman Traders", "raydean")      # "raydean" is already built in
    assert users.company_choices("+919800000041") == ["Berger", "Raydean", "Bajrang Wire", "Aman Traders"]


def test_book_in_the_chat_queues_a_booking_call_with_the_companys_terms(monkeypatch):
    """"book <number>" is the second call. Private queue: no real dialer sees it."""
    import asyncio
    from truckmatch.calls import CallQueue
    told = []

    async def tell(phone, text, chat="main"):
        told.append(text)

    monkeypatch.setattr(api, "_tell", tell)
    monkeypatch.setattr(api, "call_queue", CallQueue())
    ck, deal = _post(monkeypatch, "+919811100008", ["Berger", "Raydean"], company="Berger")
    deal.load.truck_size = "25 ton"                                  # Berger's sizes are asked before any call
    api._pending.pop(ck, None)
    asyncio.run(api._handle_ws("+919811100008", "main", "book 9876543210"))
    assert "Terms call (second call)" in told[-1] and "reads the Berger terms" in told[-1]
    q = api.call_queue.take()
    assert q["stage"] == "book" and q["number"] == "+919876543210" and q["load"]["company"] == "Berger"
    asyncio.run(api._handle_ws("+919811100008", "main", "call 9123456780"))
    assert api.call_queue.take()["stage"] == "call"


def test_the_company_is_not_named_on_a_call_but_the_goods_are_told_when_asked():
    from truckmatch.llm import T
    from truckmatch.owner_queries import call_intent
    assert call_intent("किस कंपनी से बोल रहे हो") == "company" and call_intent("आप कौन") == "who"
    assert "{by}" in T["voice"]["q_who"] and company_by("voice", "Berger") == ""        # {by} is empty: no name said
    said = LLM().speak("q_company", "voice", material="paint and putty", weight=12, open_q="")
    assert "हमारा एजेंट" in said and "Berger" not in said and "पेंट और पुट्टी" in said and "बारह टन" in said


def test_radian_is_spelt_raydean_and_the_old_spelling_still_works():
    from truckmatch import companies
    assert users.DEFAULT_COMPANIES == ["Berger", "Raydean", "Bajrang Wire"]
    assert Load(**{**_load("+919800000001").to_dict(), "pickup_date": date(2026, 12, 30), "company": "Radian"}).company == "Raydean"
    assert companies.rules("Radian") == companies.rules("Raydean") != {} and companies.md_path("Radian").name == "raydean.md"


def test_a_default_company_is_saved_and_new_chats_start_with_it_without_asking(db, monkeypatch):
    from fastapi.testclient import TestClient
    r = users.register("+919800000030", "Aman", "load_provider")
    c, h = TestClient(api.app), {"authorization": r["token"]}
    me = c.get("/me", headers=h).json()
    assert me["default_company"] == "Berger" and me["default_set"] is False
    assert me["company_defaults"]["Berger"] == {"goods": "paint and putty", "truck_type": "open_body", "truck_ton": "25 ton"}
    assert me["company_defaults"]["Raydean"] == {"truck_type": "open_body"}
    out = c.put("/me/default-company", headers=h, json={"company": "raydean"}).json()
    assert out["default_company"] == "Raydean" and out["default_set"] is True
    assert c.get("/me", headers=h).json()["default_company"] == "Raydean"                # kept
    assert c.put("/me/default-company", headers=h, json={"company": "Nobody Ltd"}).status_code == 400
    assert c.get("/me", headers=h).json()["default_company"] == "Raydean"
    # the chat: a load posted without a company takes the default; nothing is asked
    ck, deal = _post(monkeypatch, "+919800000030", users.company_choices("+919800000030"))
    assert deal.load.company == "Raydean" and api.COMPANY not in api._pending.get(ck, {}).get("missing", [])
    out = c.put("/me/default-company", headers=h, json={"company": ""}).json()           # cleared: back to Berger, asked again
    assert out["default_company"] == "Berger" and out["default_set"] is False
    for store in (api.co.deals, api._chat_load, api._load_chat, api._pending):         # a fresh chat for the same user
        for k in [k for k in store if "0030" in str(k) or k == deal.load.load_id]:
            store.pop(k)
    ck2, deal2 = _post(monkeypatch, "+919800000030", users.company_choices("+919800000030"))
    assert not deal2.load.company and api._pending[ck2]["missing"] == [api.COMPANY]


def test_only_a_load_provider_can_set_a_default_company(db):
    from fastapi.testclient import TestClient
    r = users.register("+919800000031", "Truck", "vehicle_provider")
    assert TestClient(api.app).put("/me/default-company", headers={"authorization": r["token"]}, json={"company": "Berger"}).status_code == 400
