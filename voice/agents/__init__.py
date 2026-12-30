"""The call agents. Each one is a folder with its own files for what it says and how a call goes:

    voice/agents/<name>/script.py   what it says (spoken lines)
    voice/agents/<name>/deal.py     how a call is set up (opening line, second-call terms)
    voice/agents/<name>/brain.py    how the call runs (the owner's words -> the next line)

Shared by every agent (not repeated here): the LLM and the pricing rules (truckmatch/), the database (truckmatch/db.py),
and the voice plumbing (voice/agent/: ears, mouth, turn-taking, call tracker, dialler).

Which agent calls: the request says (item["agent"]), else the TRUCKMATCH_AGENT setting, else "tezzmax".
Only the agents switched on may call: TRUCKMATCH_AGENTS_ON (comma list), default "tezzmax" only. An agent that is
switched off is never used: TezzMax makes the call (and the log says so). RR is off for now.
To add an agent: copy voice/agents/rr/ to a new folder and register it in AGENTS below.
"""
from __future__ import annotations

import importlib
import logging
import os
from dataclasses import dataclass

DEFAULT = "tezzmax"
ON_BY_DEFAULT = "tezzmax"          # RR is switched off for now: set TRUCKMATCH_AGENTS_ON=tezzmax,rr to let it call
log = logging.getLogger("truckmatch.agents")


def switched_on() -> set[str]:
    """The agents allowed to call now."""
    return {a.strip().lower() for a in os.environ.get("TRUCKMATCH_AGENTS_ON", ON_BY_DEFAULT).split(",") if a.strip()} | {DEFAULT}


@dataclass(frozen=True)
class Agent:
    name: str          # short name used in settings, requests and the database
    title: str         # how it is written
    package: str       # its folder, as a module path

    @property
    def script(self):
        return importlib.import_module(f"{self.package}.script")

    def voice(self) -> dict | None:
        """The agent's own spoken lines on top of the default ones (None: the default lines)."""
        from truckmatch.llm import voice_for
        return voice_for(getattr(self.script, "OVERRIDES", None))

    def build_deal(self, load, number, name="", truck_no="", stage="call", owner_cap=None):
        return importlib.import_module(f"{self.package}.deal").build_deal_for_agent(
            load, number, name, truck_no, stage, owner_cap)

    def brain_class(self):
        """The brain class (imports pipecat: only on the voice laptop and in tests that have it)."""
        return importlib.import_module(f"{self.package}.brain").BRAIN


AGENTS = {a.name: a for a in (
    Agent("tezzmax", "TezzMax agent", "voice.agents.tezzmax"),
    Agent("rr", "RR agent", "voice.agents.rr"),
)}


def get_agent(name: str | None = None) -> Agent:
    """The agent called `name`; None or empty: the TRUCKMATCH_AGENT setting, else TezzMax. An unknown name is an error:
    a call must never be made by an agent nobody chose."""
    name = (name or os.environ.get("TRUCKMATCH_AGENT") or DEFAULT).strip().lower()
    if name not in AGENTS:
        raise ValueError(f"unknown call agent {name!r}; the agents are: {', '.join(AGENTS)}")
    if name not in switched_on():
        log.warning("the %s is switched off: the %s makes this call", AGENTS[name].title, AGENTS[DEFAULT].title)
        return AGENTS[DEFAULT]
    return AGENTS[name]


def brain_for(co):
    """The brain class of the agent that built this call's deal (the Coordinator carries its name)."""
    return get_agent(getattr(co, "agent", None)).brain_class()
