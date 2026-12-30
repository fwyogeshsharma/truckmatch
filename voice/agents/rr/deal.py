"""RR agent: how one call is set up. Its own job is the check-in call (stage "checkin"): a driver whose booking is confirmed
is asked where he is now. Any other stage is set up as the TezzMax agent does it, said in the RR lines
(voice/agents/rr/script.py).
"""
from datetime import date

from truckmatch.agents import Coordinator, Message
from truckmatch.schemas import Load, Truck
from voice.agents.tezzmax.deal import build_deal


def build_checkin_deal(load: dict, number: str, name: str = "", truck_no: str = ""):
    """(Coordinator, truck_id) for the check-in call: no price, no offer. Only the opening question is waiting."""
    from voice.agents import get_agent
    L = Load(**{**load, "pickup_date": date.fromisoformat(load["pickup_date"])})
    co = Coordinator()
    co.agent = "rr"
    co.llm.voice_script = get_agent("rr").voice()
    co.voice_phones.add(number)
    co.add_trucks([Truck("T1", "O1", name or "Sir", number, truck_no or "-", L.truck_type, max(L.weight_tonnes, 1), L.origin,
                         L.pickup_date, [L.destination])])
    co.checkin = {"load_id": L.load_id, "origin": L.origin.title(), "dest": L.destination.title()}
    text = co._say("checkin_open", "voice", origin=L.origin.title(), dest=L.destination.title(), company=L.company)
    co.outbox = [Message(number, "carrier", L.load_id, text.strip())]
    return co, "T1"


def build_deal_for_agent(load, number, name="", truck_no="", stage="call", owner_cap=None):
    """Called by voice.agents: an RR call, said in the RR lines."""
    from voice.agents import get_agent
    if stage == "checkin":
        return build_checkin_deal(load, number, name, truck_no)
    return build_deal(load, number, name, truck_no, stage, owner_cap, script=get_agent("rr").voice(), agent="rr")
