"""Chat commands that make the voice laptop phone truck owners.

    call <phone number>                  one number
    call all  /  call above              every "Ph:" number in the last truck list sent to you, one by one
    call stop                            drop the numbers not dialled yet

The backend holds the requests; voice/agent/dial_watch.py takes them one at a time.
"""
from __future__ import annotations

import re
import time
from datetime import date

IDLE_TTL_SECS = 120             # nobody picking requests up: drop them, never dial later when nobody expects it
_ONE = re.compile(r"""^\s*call\s+["'“‘]?(\+?[\d\s\-]+?)["'”’]?\s*$""", re.I)
_ALL = re.compile(r"""^\s*call\s+["'“‘]?(all|(all\s+)?(of\s+)?(the\s+)?above)"""
                  r"""(\s+(the\s+)?(truck\s+)?(owners?|transporters?|trucks?|numbers?|list))?["'”’]?\s*$""", re.I)
_STOP = re.compile(r"^\s*(call\s+stop|stop\s+call(s|ing)?)\s*$", re.I)
_LISTED = re.compile(r"Ph:\s*(?:\+?91)?([6-9]\d{9})(?!\d)")


def command_of(text: str) -> str | None:
    """'one', 'all', 'stop' or None (not a call command)."""
    return "one" if _ONE.match(text) else "all" if _ALL.match(text) else "stop" if _STOP.match(text) else None


def call_number(text: str) -> str | None:
    """'call 98765 43210' -> '+919876543210'. Only a complete Indian mobile number: never guess or cut digits."""
    m = _ONE.match(text)
    if not m:
        return None
    d = re.fullmatch(r"(?:\+?91|0)?([6-9]\d{9})", re.sub(r"[\s\-]", "", m.group(1)))
    return "+91" + d.group(1) if d else None


def listed_trucks(message: str) -> list[dict]:
    """The trucks in a list made by route_history.format_truck_list, in order, each number once."""
    out, seen = [], set()
    for line in message.splitlines():
        m = _LISTED.search(line)
        if not m or "+91" + m.group(1) in seen:
            continue
        seen.add("+91" + m.group(1))
        parts = [p.strip() for p in re.sub(r"^\s*\d+\.\s*", "", line[:m.start()]).split("|") if p.strip()]
        truck_no = next((p for p in parts if re.search(r"\d", p)), "")
        name = next((p for p in parts if p != truck_no), "")
        out.append({"number": "+91" + m.group(1), "name": name, "truck_no": truck_no})
    return out


def build_deal(load: dict, number: str, name: str = "", truck_no: str = ""):
    """(Coordinator, truck_id) with the opening offer for this load waiting in the outbox, for one owner."""
    from .agents import Coordinator
    from .schemas import Load, Truck
    L = Load(**{**load, "pickup_date": date.fromisoformat(load["pickup_date"])})
    truck = Truck("T1", "O1", name or "Sir", number, truck_no or "-",
                  L.truck_type, max(L.weight_tonnes, 1), L.origin, L.pickup_date, [L.destination])
    co = Coordinator()
    co.voice_phones.add(number)
    co.add_trucks([truck])
    co.post_load(L)
    co.shipper_reply(L.load_id, "ok")           # typing the call command is the shipper's go-ahead
    co.outbox = [m for m in co.outbox if m.role == "carrier"]
    if not co.outbox:
        raise ValueError(f"no offer could be made for load {L.load_id}")
    return co, "T1"


class CallQueue:
    """The numbers still to be dialled, in order. A new command replaces the old list."""

    def __init__(self):
        self._items: list[dict] = []
        self._touched = 0.0
        self.requester = ""             # who typed the command: gets the results

    def put(self, items: list[dict], requester: str = ""):
        self._items, self.requester = list(items), requester
        self.touch()

    def touch(self):
        self._touched = time.monotonic()

    def clear(self) -> int:
        n, self._items = len(self._items), []
        return n

    def __len__(self):
        return len(self._items)

    def take(self) -> dict | None:
        if time.monotonic() - self._touched > IDLE_TTL_SECS:
            self.clear()
        if not self._items:
            return None
        self.touch()
        return self._items.pop(0)
