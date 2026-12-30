"""TezzMax agent: builds one call's deal (the Coordinator with the opening line waiting) for one truck owner.

This is the first-call and second-call set-up. The RR agent has its own copy (voice/agents/rr/deal.py).
"""
from __future__ import annotations

from datetime import date

from truckmatch import companies
from truckmatch.agents import Coordinator, Message
from truckmatch.schemas import Load, Truck


def build_deal(load: dict, number: str, name: str = "", truck_no: str = "", stage: str = "call", owner_cap: float | None = None,
               script: dict | None = None, agent: str = "tezzmax"):
    """(Coordinator, truck_id) with the opening offer for this load waiting in the outbox, for one owner.
    stage "book" is the second call: no offer; the opening is the company's terms, read in parts (see companies.py).
    script: the agent's own spoken lines (llm.voice_for); agent: its name, kept on the Coordinator for the brain."""
    if stage == "checkin":                      # the check-in call is the RR agent's job: never a price offer to a booked driver
        raise ValueError("only the RR agent makes check-in calls (is it switched on? TRUCKMATCH_AGENTS_ON=tezzmax,rr)")
    L = Load(**{**load, "pickup_date": date.fromisoformat(load["pickup_date"])})
    truck = Truck("T1", "O1", name or "Sir", number, truck_no or "-",
                  L.truck_type, max(L.weight_tonnes, 1), L.origin, L.pickup_date, [L.destination])
    co = Coordinator()
    co.agent = agent
    co.llm.voice_script = script                 # said in this agent's words from the first line (the opening offer too)
    co.voice_phones.add(number)
    co.add_trucks([truck])
    co.post_load(L)
    if owner_cap and stage != "book" and L.load_id in co.deals:       # what he agreed to last time is the most we pay him
        deal = co.deals[L.load_id]
        deal.ceiling = min(deal.ceiling, float(owner_cap)) if deal.ceiling else float(owner_cap)
        co._trace("owner_cap", cap=float(owner_cap), ceiling=deal.ceiling, rule="his last agreed price on this route is his ceiling")
    if stage == "book":
        groups = companies.second_call_groups(L.company)
        sc = companies.rules(L.company).get("second_call", {})
        co.second_call = {"company": L.company, "groups": groups, "asks": companies.second_call_asks(L.company),
                          "payment": companies.second_call_payment(L.company), "where": sc.get("where_hi", ""),
                          "terms_en": [" ".join(g["en"]) for g in sc.get("groups", [])],     # for the model to pick from
                          "amounts": bool(sc.get("where_hi")),    # the terms say the amounts (Berger)
                          "price": None}                          # agreed on the first call (dial_watch fills it in): told if he asks
        co.outbox = []
        facts = dict(origin=L.origin.title(), dest=L.destination.title(), company=L.company,
                     date=L.pickup_date.strftime("%d %b"))          # spoken as "तीस दिसंबर" (as on the first call)
        from truckmatch.hindi import amount_to_hindi_words
        first = ([co._say("book_open_listen" if len(groups) > 1 else "book_open_listen_one", "voice", **facts, n=amount_to_hindi_words(len(groups), rupaye=False))] if groups
                 else [co._say("book_open_plain", "voice", **facts) + " " + co._say("book_final_plain", "voice")])
        co.outbox = [Message(number, "carrier", L.load_id, t.strip()) for t in first]
        return co, "T1"
    co.shipper_reply(L.load_id, "ok")           # typing the call command is the shipper's go-ahead
    co.outbox = [m for m in co.outbox if m.role == "carrier"]
    if not co.outbox:
        raise ValueError(f"no offer could be made for load {L.load_id}")
    return co, "T1"


def build_deal_for_agent(load, number, name="", truck_no="", stage="call", owner_cap=None):
    """Called by voice.agents: this agent's call, said in its own lines."""
    from voice.agents import get_agent
    return build_deal(load, number, name, truck_no, stage, owner_cap, script=get_agent("tezzmax").voice(), agent="tezzmax")
