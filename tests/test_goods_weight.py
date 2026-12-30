"""Goods can be given any time; a ton figure is the goods weight or the truck size (asked when it could be either); the
goods may never weigh more than the truck carries."""
import asyncio
from datetime import date

import pytest

from truckmatch import api, companies
from truckmatch.calls import CallQueue
from truckmatch.ingest import find_material
from tests.test_truck_size import clean_api_state  # noqa: F401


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


def _load(chat_id="g1"):
    return api._chat_deal(api._ck("+919800000123", chat_id)).load


def test_which_figure_is_the_goods_and_which_the_truck():
    f = companies.ton_figures
    assert f("12 ton open body") == [(12.0, None)] and f("12 ton container") == [(12.0, None)]
    assert f("20 ton material 25 ton truck") == [(20.0, "goods"), (25.0, "truck")]
    assert f("25 ton truck 20 ton maal") == [(25.0, "truck"), (20.0, "goods")]
    assert f("25 ton ki gaadi") == [(25.0, "truck")] and f("truck size 25 ton") == [(25.0, "truck")]
    assert f("goods weight 12 ton") == [(12.0, "goods")] and f("12 ton paint") == [(12.0, "goods")] and f("500 kg") == [(0.5, "goods")]
    assert companies.size_tonnes("12 wheel") == 25 and companies.size_tonnes("20 feet") is None
    assert companies.fitting_sizes("Berger", 12) == ["18 ton", "25 ton", "30 ton"]


def test_goods_said_any_way_are_found():
    assert find_material("material is putty") == "putty" and find_material("maal ka naam tiles") == "tiles"
    assert find_material("putty") == "putty" and find_material("goods weight 12 ton") == "general"


def test_12_ton_alone_is_asked_goods_or_truck_and_the_truck_must_carry_the_goods(chat):
    chat("Need truck Mumbai to Delhi 12 ton open body tomorrow paint")
    out = chat("berger")
    assert "Is 12 ton the goods weight or the truck size?" in out
    out = chat("call 9876543210")                                         # held until it is answered
    assert "Before calling" in out and "goods weight or the truck size" in out and len(api.call_queue) == 0
    out = chat("1")
    assert "Goods weight: 12 ton." in out and "For 12 ton of goods: 18 ton, 25 ton, 30 ton." in out
    out = chat("9 ton")
    assert "12 ton of goods cannot go on a 9 ton truck" in out and _load().truck_size == ""
    out = chat("18 ton")
    assert "Truck size: 18 ton." in out and _load().truck_size == "18 ton" and _load().weight_tonnes == 12
    assert len(api.call_queue) == 1                                       # the held call goes now


def test_12_ton_as_the_truck_then_the_goods_weight_is_asked(chat):
    chat("Need truck Mumbai to Delhi 12 ton open body tomorrow paint")
    chat("berger")
    out = chat("2")
    assert "12 ton is not a truck size Berger takes" in out and "For 12 ton of goods" not in out
    out = chat("18 ton")
    assert "How many ton of goods will go on the 18 ton truck? It can be at most 18 ton" in out
    out = chat("20")
    assert "20 ton of goods cannot go on a 18 ton truck" in out
    out = chat("10 ton")
    assert "Goods weight: 10 ton." in out and _load().weight_tonnes == 10 and _load().truck_size == "18 ton"


def test_labelled_figures_are_not_asked(chat):
    chat("Need truck Mumbai to Delhi 25 ton truck 20 ton maal tomorrow paint")
    out = chat("berger")
    assert "goods weight or the truck size" not in out
    assert (_load().weight_tonnes, _load().truck_size) == (20, "25 ton")


def test_only_a_truck_size_asks_the_goods_weight(chat):
    chat("Need truck Mumbai to Delhi 25 ton truck tomorrow paint")
    out = chat("berger")
    assert "How many ton of goods will go on the 25 ton truck?" in out
    assert "30 ton of goods cannot go on a 25 ton truck" in chat("30")
    assert "Goods weight: 20 ton." in chat("20") and _load().weight_tonnes == 20


def test_goods_heavier_than_any_truck_of_the_company(chat):
    chat("Need truck Mumbai to Delhi 32 ton open body tomorrow paint")
    chat("berger")
    out = chat("goods")                                                   # not taken as feedback ("goods" is not "good")
    assert "No Berger truck carries 32 ton of goods (the biggest is 30 ton)" in out


def test_goods_can_be_given_any_time_and_a_heavier_weight_asks_the_truck_again(chat):
    chat("Need truck Mumbai to Delhi 12 ton paint open body tomorrow")
    chat("berger")
    chat("yes")                                                           # the usual 25 ton truck
    assert _load().truck_size == "25 ton"
    assert "Updated: putty." in chat("material is putty") and _load().material == "putty"
    out = chat("make it 28 ton")
    assert "28 ton of goods cannot go on a 25 ton truck" in out and _load().truck_size == ""
    assert "Truck size: 30 ton." in chat("30 ton")


def test_the_form_is_never_asked_goods_or_truck(monkeypatch, clean_api_state):  # noqa: F811
    from truckmatch.schemas import Load
    monkeypatch.setattr(api, "company_choices", lambda p: ["Berger"])
    ck = api._ck("+919800000124", "f1")
    L = Load("LF-1", "S1", "Ravi", "+919800000124", "pune", "chennai", 12, "open_body", date.today(), company="Berger",
             truck_size="25 ton", material="paint")
    api._post_load(ck, L, "", "en", remind=False)
    assert ck not in api._pending


def test_the_same_call_sent_again_while_held_is_made_and_said_once(chat):
    chat("Need truck Mumbai to Delhi 12 ton paint")
    chat("berger")
    chat("25 ton")                                                        # the date and truck type are still open
    for _ in range(4):
        assert "Before calling" in chat("call 9876500011")
    out = chat("ok")
    assert out.count("Calling for") == 1 and len(api.call_queue) == 1


def test_a_call_result_reaches_the_chat_even_if_the_backend_lost_the_call(chat):
    chat("Need truck Mumbai to Delhi 12 ton paint")
    chat("berger")
    chat("25 ton")
    chat("call 9876500011")
    chat("ok")
    item = asyncio.run(api.next_call())
    api.call_queue._out, api.call_queue.requester = None, ""         # e.g. the backend restarted during the call
    told = []

    async def tell(phone, text, chat="main"):
        told.append((phone, chat, text))
    api._tell = tell
    asyncio.run(api.call_result(api.CallResult(number=item["number"], result="booked", booked=True, price=27400,
                                               trace={"load": item["load"], "stage": "call"})))
    assert any(p == "+919800000123" and c == "g1" and "✅ YES" in t and "27,400" in t for p, c, t in told), told
