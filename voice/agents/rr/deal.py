"""RR agent: how one call is set up (the opening line, the second-call terms).

It starts as the TezzMax set-up, said in the RR script (voice/agents/rr/script.py). To change how an RR call opens or what
the second call reads, write the new set-up here in place of the call to the TezzMax one.
"""
from voice.agents.tezzmax.deal import build_deal


def build_deal_for_agent(load, number, name="", truck_no="", stage="call", owner_cap=None):
    """Called by voice.agents: an RR call, said in the RR lines."""
    from voice.agents import get_agent
    return build_deal(load, number, name, truck_no, stage, owner_cap, script=get_agent("rr").voice(), agent="rr")
