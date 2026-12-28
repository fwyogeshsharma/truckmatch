"""Chat commands that make the voice laptop phone truck owners.

    call <phone number>                  one number
    call <number>, <number>, <number>    several, one after another
    call all  /  call above              every "Ph:" number in the last truck list sent to you, one by one
    call stop                            drop the numbers not dialled yet
    book <number>  /  book all           the second call: the company's terms are read, then a final yes books it

The backend holds the requests; voice/agent/dial_watch.py takes them one at a time.
"""
from __future__ import annotations

import re
import time
from datetime import date

IDLE_TTL_SECS = 120             # nobody picking requests up: drop them, never dial later when nobody expects it
_ONE = re.compile(r"""^\s*call\s+((?:[\d\s+\-,;/&."'“”‘’]|\band\b|\baur\b)*\d(?:[\s,;."'”’])*)$""", re.I)
CALL_TTL_SECS = 660             # longest one call can keep the others waiting (dial_watch.WINDOW_SECS and a margin)
_BETWEEN = re.compile(r"[,;/&\n]|\band\b|\baur\b", re.I)
_ALL = re.compile(r"""^\s*call\s+["'“‘]?(all|(all\s+)?(of\s+)?(the\s+)?above)"""
                  r"""(\s+(the\s+)?(truck\s+)?(owners?|transporters?|trucks?|numbers?|list))?["'”’]?\s*$""", re.I)
_STOP = re.compile(r"^\s*(call\s+stop|stop\s+call(s|ing)?)\s*$", re.I)
_BOOK = re.compile(r"^\s*book\b", re.I)
_LISTED = re.compile(r"Ph:\s*(?:\+?91)?([6-9]\d{9})(?!\d)")


def command_of(text: str) -> str | None:
    """'one', 'all', 'stop' or None (not a call command)."""
    return "one" if _ONE.match(text) else "all" if _ALL.match(text) else "stop" if _STOP.match(text) else None


def call_number(text: str) -> str | None:
    """'call 98765 43210' -> '+919876543210'. Only a complete Indian mobile number: never guess or cut digits."""
    good, bad = call_numbers(text)
    return good[0] if len(good) == 1 and not bad else None


def _mobile(part: str) -> str | None:
    d = re.fullmatch(r"(?:\+?91|0)?([6-9]\d{9})", re.sub(r"[\s\-.\"'“”‘’]", "", part))
    return "+91" + d.group(1) if d else None


def call_numbers(text: str) -> tuple[list[str], list[str]]:
    """'call 9876543210, 91234 56780' -> (complete numbers in the order typed, each once; parts that are not one)."""
    m = _ONE.match(_BOOK.sub("call", text, count=1))
    good, bad = [], []
    for part in _BETWEEN.split(m.group(1)) if m else []:
        if not re.search(r"\d", part):
            continue                                 # "a, , b" or a comma at the end
        whole = _mobile(part)
        words = [whole] if whole else [_mobile(w) for w in part.split()]     # also "9876543210 9123456780"
        if all(words):
            good += [n for n in words if n not in good]
        else:
            bad.append(part.strip())
    return good, bad


def book_command_of(text: str) -> str | None:
    """'one' or 'all' for the second (booking) call: "book 9876543210", "book all". None for anything else."""
    if not _BOOK.match(text):
        return None
    c = command_of(_BOOK.sub("call", text, count=1))
    return c if c in ("one", "all") else None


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


def build_deal(load: dict, number: str, name: str = "", truck_no: str = "", stage: str = "call", owner_cap: float | None = None):
    """(Coordinator, truck_id) with the opening offer for this load waiting in the outbox, for one owner.
    stage "book" is the second call: no offer; the opening is the company's terms, read in parts (see companies.py)."""
    from . import companies
    from .agents import Coordinator, Message
    from .schemas import Load, Truck
    L = Load(**{**load, "pickup_date": date.fromisoformat(load["pickup_date"])})
    truck = Truck("T1", "O1", name or "Sir", number, truck_no or "-",
                  L.truck_type, max(L.weight_tonnes, 1), L.origin, L.pickup_date, [L.destination])
    co = Coordinator()
    co.voice_phones.add(number)
    co.add_trucks([truck])
    co.post_load(L)
    if owner_cap and stage != "book" and L.load_id in co.deals:       # what he agreed to last time is the most we pay him
        deal = co.deals[L.load_id]
        deal.ceiling = min(deal.ceiling, float(owner_cap)) if deal.ceiling else float(owner_cap)
        co._trace("owner_cap", cap=float(owner_cap), ceiling=deal.ceiling, rule="his last agreed price on this route is his ceiling")
    if stage == "book":
        groups = companies.second_call_groups(L.company)
        co.second_call = {"company": L.company, "groups": groups, "asks": companies.second_call_asks(L.company),
                          "payment": companies.second_call_payment(L.company)}
        co.outbox = []
        facts = dict(origin=L.origin.title(), dest=L.destination.title(), company=L.company)
        from .hindi import amount_to_hindi_words
        first = ([co._say("book_open_listen" if len(groups) > 1 else "book_open_listen_one", "voice", **facts, n=amount_to_hindi_words(len(groups), rupaye=False))] if groups
                 else [co._say("book_open_plain", "voice", **facts) + " " + co._say("book_final_plain", "voice")])
        co.outbox = [Message(number, "carrier", L.load_id, t.strip()) for t in first]
        return co, "T1"
    co.shipper_reply(L.load_id, "ok")           # typing the call command is the shipper's go-ahead
    co.outbox = [m for m in co.outbox if m.role == "carrier"]
    if not co.outbox:
        raise ValueError(f"no offer could be made for load {L.load_id}")
    return co, "T1"


class CallQueue:
    """The numbers still to be dialled, in order. A new command adds to the end of the list."""

    def __init__(self):
        self._items: list[dict] = []
        self._touched = 0.0
        self._out: dict | None = None   # handed to the laptop, result not in yet
        self.requester = ""             # who asked for the call that is on: gets its result

    def put(self, items: list[dict], requester: str = "") -> int:
        """Adds the numbers that are not waiting already. Returns how many calls are waiting now."""
        # While a call is on nobody takes numbers, so waiting ones are not old: a call can last minutes.
        if time.monotonic() - self._touched > (CALL_TTL_SECS if self._out else IDLE_TTL_SECS):
            self.clear()
        for i in items:
            i = {**i, "requester": requester}
            if not any(self._key(i) == self._key(w) for w in self._items):
                self._items.append(i)
        self._touched = time.monotonic()
        return len(self._items)

    @staticmethod
    def _key(i: dict) -> tuple:
        return i["number"], (i.get("load") or {}).get("load_id"), i.get("requester"), i.get("stage", "call")

    def finished(self, booked: bool = False) -> int:
        """The call is over: the next number is wanted now. Booked: one load needs one truck, so the numbers waiting
        for the same load are dropped (not those for other loads). Returns how many were dropped."""
        out, self._out, self._touched = self._out, None, time.monotonic()
        if not (booked and out):
            return 0
        keep = [i for i in self._items if self._key(i)[1:] != self._key(out)[1:]]
        n, self._items = len(self._items) - len(keep), keep
        return n

    def drop_load(self, load_id: str) -> int:
        """The waiting calls for one load (its chat was deleted). A call already on goes on."""
        keep = [i for i in self._items if (i.get("load") or {}).get("load_id") != load_id]
        n, self._items = len(self._items) - len(keep), keep
        return n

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
        self._touched, self._out = time.monotonic(), self._items.pop(0)
        self.requester = self._out["requester"]
        return {k: v for k, v in self._out.items() if k != "requester"}
