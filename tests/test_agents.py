"""The two call agents (TezzMax, RR): each has its own script, deal and brain; the LLM, pricing and database are shared."""
from datetime import date, timedelta

import pytest

from truckmatch.calls import CallQueue, build_deal
from voice.agents import AGENTS, brain_for, get_agent

LOAD = {"load_id": "AG1", "shipper_id": "S1", "shipper_name": "Ravi", "phone": "+919800000001", "origin": "pune",
        "destination": "chennai", "weight_tonnes": 25, "truck_type": "open_body",
        "pickup_date": (date.today() + timedelta(days=2)).isoformat(), "company": "Berger", "material": "paint"}


@pytest.fixture(autouse=True)
def _rr_switched_on(request, monkeypatch):
    """RR is off in the app for now; these tests check how it works once switched on (except the one about off)."""
    if "switched_off" not in request.node.name:
        monkeypatch.setenv("TRUCKMATCH_AGENTS_ON", "tezzmax,rr")


def test_rr_is_switched_off_for_now_and_tezzmax_makes_every_call(monkeypatch):
    import asyncio
    from truckmatch import api
    from voice.agents.tezzmax.brain import TezzMaxBrain
    monkeypatch.delenv("TRUCKMATCH_AGENTS_ON", raising=False)
    assert get_agent("rr").name == "tezzmax" and get_agent().name == "tezzmax"
    monkeypatch.setenv("TRUCKMATCH_AGENT", "rr")                                       # even the server setting
    assert get_agent().name == "tezzmax"
    co, text = _opening("rr")
    assert "तेज़ सेतु" in text and "रोलिंग रेडियस" not in text and co.agent == "tezzmax"
    co.agent = "rr"                                                                     # a call set up before the switch
    assert brain_for(co) is TezzMaxBrain
    q = CallQueue()
    monkeypatch.setattr(api, "call_queue", q)
    q.put([{"number": "+919811100009", "load": LOAD, "stage": "call", "agent": "rr"}], requester="+919800000001#t1")
    assert asyncio.run(api.next_call())["agent"] == "tezzmax"
    with pytest.raises(ValueError):
        get_agent("nobody")


def _opening(agent, stage="call"):
    co, tid = build_deal(LOAD, "+919811100001", agent=agent, stage=stage)
    return co, " ".join(m.text for m in co.outbox)


def test_the_two_agents_are_registered_and_an_unknown_one_is_refused(monkeypatch):
    monkeypatch.delenv("TRUCKMATCH_AGENT", raising=False)
    assert set(AGENTS) == {"tezzmax", "rr"} and get_agent().name == "tezzmax"
    assert get_agent("RR").name == "rr"
    monkeypatch.setenv("TRUCKMATCH_AGENT", "rr")
    assert get_agent().name == "rr" and get_agent("tezzmax").name == "tezzmax"          # the request wins over the setting
    with pytest.raises(ValueError):
        get_agent("nobody")                                                              # never called by an agent nobody chose


def test_tezzmax_speaks_as_before_and_rr_in_its_own_words(monkeypatch):
    monkeypatch.delenv("TRUCKMATCH_AGENT", raising=False)
    _, tez = _opening("tezzmax")
    _, rr = _opening("rr")
    assert "तेज़ सेतु" in tez and "रोलिंग रेडियस" not in tez
    assert "रोलिंग रेडियस" in rr and "तेज़ सेतु" not in rr
    assert _opening(None)[1] == tez                                                      # no agent named: TezzMax
    assert tez.replace("तेज़ सेतु", "X") == rr.replace("रोलिंग रेडियस", "X")             # only the lines that differ are RR's own


def test_rr_second_call_opens_in_its_words_and_unchanged_lines_are_inherited():
    co, text = _opening("rr", "book")
    assert "रोलिंग रेडियस" in text and "तेज़ सेतु" not in text and co.agent == "rr"
    assert co.llm.voice["voice_go_on"] == get_agent("tezzmax").script.VOICE["voice_go_on"]    # not listed in RR: TezzMax's line


def test_the_agents_scripts_do_not_leak_into_each_other():
    from truckmatch.llm import T
    build_deal(LOAD, "+919811100001", agent="rr")
    assert "तेज़ सेतु" in T["voice"]["carrier_offer"]                                      # the default lines are untouched
    co, _ = build_deal(LOAD, "+919811100002", agent="tezzmax")
    assert co.llm.voice_script is None or "तेज़ सेतु" in co.llm.voice_script["carrier_offer"]


def test_rr_lines_follow_the_voices_gender(monkeypatch):
    from truckmatch import llm
    monkeypatch.setattr(llm, "_gender", "male")
    male = get_agent("rr").voice()
    assert "बोल रहा हूँ" in male["carrier_offer"] and "बोल रही हूँ" not in male["carrier_offer"]


def test_the_ceiling_still_applies_for_either_agent():
    for agent in ("tezzmax", "rr"):
        co, tid = build_deal(LOAD, "+919811100003", agent=agent, owner_cap=20000)
        deal = next(iter(co.deals.values()))
        assert deal.ceiling == 20000 and deal.threads[tid].offer <= 20000


def test_a_call_request_names_the_agent(monkeypatch):
    import asyncio
    from truckmatch import api
    monkeypatch.delenv("TRUCKMATCH_AGENT", raising=False)
    q = CallQueue()
    monkeypatch.setattr(api, "call_queue", q)
    q.put([{"number": "+919811100004", "load": LOAD, "stage": "call"}], requester="+919800000001#t1")
    assert asyncio.run(api.next_call())["agent"] == "tezzmax"
    monkeypatch.setenv("TRUCKMATCH_AGENT", "rr")
    q.put([{"number": "+919811100005", "load": LOAD, "stage": "call"}], requester="+919800000001#t1")
    assert asyncio.run(api.next_call())["agent"] == "rr"
    q.put([{"number": "+919811100006", "load": LOAD, "stage": "call", "agent": "tezzmax"}], requester="+919800000001#t1")
    assert asyncio.run(api.next_call())["agent"] == "tezzmax"                            # a request's own choice wins


def test_each_agent_has_its_own_brain_class_when_pipecat_is_there():
    pytest.importorskip("loguru")
    pytest.importorskip("pipecat")
    from voice.agents.rr.brain import RRBrain
    from voice.agents.tezzmax.brain import TezzMaxBrain
    co, _ = build_deal(LOAD, "+919811100007", agent="rr")
    assert brain_for(co) is RRBrain and issubclass(RRBrain, TezzMaxBrain)
    assert brain_for(build_deal(LOAD, "+919811100008", agent="tezzmax")[0]) is TezzMaxBrain
