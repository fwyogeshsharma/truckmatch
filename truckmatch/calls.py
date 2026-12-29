"""Chat commands that make the voice laptop phone truck owners.

    call <phone number>                  one number
    call <number>, <number>, <number>    several, one after another
    call all  /  call above              every "Ph:" number in the last truck list sent to you, one by one
    call stop                            drop the numbers not dialled yet
    book <number>  /  book all           the second call: the company's terms are read, then a final yes books it

The backend holds the requests; voice/agent/dial_watch.py takes them one at a time.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, datetime
from pathlib import Path

log = logging.getLogger("truckmatch.calls")
RESTORE_MAX_AGE_SECS = 3600     # after a restart, calls waiting longer than this are not dialled (nobody expects them)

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



# ------------------------------------------------------------------ every way of asking, in one place
# A message is a call command only when every word in it is one of these (plus phone numbers and T1, T2 labels),
# so "call me tomorrow about the price" stays a chat message.
_NUMBER = re.compile(r"(?<!\d)(?:\+?91[\s-]?|0)?[6-9](?:[\s-]?\d){9}(?!\d)")
_DIGITS = re.compile(r"\d[\d\s-]*\d|\d")
_LABEL = re.compile(r"\bt\s?(\d{1,3})\b", re.I)
_QUESTION = re.compile(r"\?|\b(kya|kab|kaun|kitne|kitna|kitni|how|what|when|why|who|hua|hui|hue)\b", re.I)
_BOOK_W = {"book", "booked", "confirm", "confirmed", "second", "2nd", "terms", "term"}
_AGAIN_W = {"again", "retry", "recall", "back", "dobara", "dubara", "phir", "fir", "wapas", "later"}
_CALL_W = {"call", "calls", "calling", "phone", "dial", "ring"}
_BEST_W = {"best", "top", "yes", "agreed", "haan"}
_STOP_W = {"stop", "cancel", "band", "ruko", "ruk", "jao"}
_FILLER = {"all", "everyone", "everybody", "them", "they", "him", "above", "list", "the", "of", "sab", "sabko", "sabhi",
           "ko", "karo", "kar", "do", "kardo", "kijiye", "karna", "karwao", "karao", "lagao", "please", "pls", "plz",
           "start", "owner", "owners", "truck", "trucks", "number", "numbers", "no", "nos", "these", "this", "those",
           "ye", "yeh", "ve", "ye", "in", "inko", "unko", "inhe", "unhe", "to", "for", "and", "aur", "or", "se", "ones",
           "one", "said", "are", "is", "has", "have", "been", "now", "abhi", "ke", "liye", "wale", "waale", "jo", "make",
           "send", "a", "an", "it", "on", "with", "next", "ka", "ki", "par", "pe", "hai", "hain", "done", "pakka",
           "pakke", "ok", "okay", "final", "round", "only", "sirf", "bhi", "time", "&", "/", "+"}


def numbers_in(text: str) -> tuple[list[str], list[str]]:
    """Complete mobile numbers in the text, in order, each once; and digit groups that are not one (a typo)."""
    good = []
    for m in _NUMBER.finditer(text):
        n = _mobile(m.group(0))
        if n and n not in good:
            good.append(n)
    rest = _LABEL.sub(" ", _NUMBER.sub(" ", text))
    bad = [d.strip() for d in _DIGITS.findall(rest) if len(re.sub(r"\D", "", d)) >= 3]
    return good, bad


def parse(text: str) -> dict | None:
    """What a chat message asks the voice laptop to do, or None (not a call command).
    {"stage": "call" | "book", "mode": "list" | "one" | "again" | "best" | "stop", "numbers": [...], "labels": ["T1"], "bad": [...]}
      call / call all / call above / sabko call karo   -> call, list   (the truck list sent in the chat)
      call 98..., 91...  /  call T2                    -> call, one
      call again / call T2 again / retry               -> call, again  (no numbers: the later / not clear / not picked ones)
      book all / make second call / confirmed / call best -> book, best (the owners who said yes)
      confirmed 98...  /  T1, T3 booked  /  second call to 98...  -> book, one
      call stop / stop calls / cancel calls            -> stop"""
    t = " ".join((text or "").split())
    if not t or len(t) > 200 or _QUESTION.search(_NUMBER.sub(" ", t)):
        return None
    numbers, bad = numbers_in(t)
    labels = [f"T{int(x)}" for x in _LABEL.findall(_NUMBER.sub(" ", t))]
    words = re.findall(r"[a-z0-9&/+]+", _LABEL.sub(" ", _NUMBER.sub(" ", t)).lower().replace("-", " "))
    words = [w for w in words if not w.isdigit()]
    vocab = _BOOK_W | _AGAIN_W | _CALL_W | _BEST_W | _STOP_W | _FILLER
    if not words or any(w not in vocab for w in words):
        return None
    ws = set(words)
    if ws & _STOP_W and ws & _CALL_W and not (numbers or labels or bad):
        return {"stage": "call", "mode": "stop", "numbers": [], "labels": [], "bad": []}
    if ws & _STOP_W:
        return None
    refs = bool(numbers or labels or bad)
    if ws & _BOOK_W:
        return {"stage": "book", "mode": "one" if refs else "best", "numbers": numbers, "labels": labels, "bad": bad}
    if not ws & (_CALL_W | _AGAIN_W):
        return None
    if ws & _AGAIN_W:
        return {"stage": "call", "mode": "again", "numbers": numbers, "labels": labels, "bad": bad}
    if ws & _BEST_W and not refs:                       # "call the best ones": they said yes, the next call is the terms
        return {"stage": "book", "mode": "best", "numbers": [], "labels": [], "bad": []}
    return {"stage": "call", "mode": "one" if refs else "list", "numbers": numbers, "labels": labels, "bad": bad}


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
        facts = dict(origin=L.origin.title(), dest=L.destination.title(), company=L.company,
                     date=L.pickup_date.strftime("%d %b"))          # spoken as "तीस दिसंबर" (as on the first call)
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

    def __init__(self, store: str | Path | None = None):
        self._items: list[dict] = []
        self._touched = 0.0
        self._out: dict | None = None   # handed to the laptop, result not in yet
        self.requester = ""             # who asked for the call that is on: gets its result
        self.store = Path(store) if store else None     # one file per user: logs/call_queue/<phone digits>.json

    # ---------------------------------------------------------------- kept across a restart, one file per user
    @staticmethod
    def _user(requester: str) -> str:
        return re.sub(r"\D", "", (requester or "").split("#")[0]) or "unknown"

    def _save(self) -> None:
        if not self.store:
            return
        users: dict[str, dict] = {}
        for i in self._items:
            users.setdefault(self._user(i.get("requester", "")), {"items": [], "out": None})["items"].append(i)
        if self._out:
            users.setdefault(self._user(self._out.get("requester", "")), {"items": [], "out": None})["out"] = self._out
        try:
            self.store.mkdir(parents=True, exist_ok=True)
            now = datetime.now().isoformat(timespec="seconds")
            for u, rec in users.items():
                f = self.store / f"{u}.json"
                tmp = f.with_suffix(".tmp")
                tmp.write_text(json.dumps({"saved": now, **rec}, ensure_ascii=False, default=str), encoding="utf-8")
                tmp.replace(f)                                  # never a half-written file
            for f in self.store.glob("*.json"):
                if f.stem not in users:                         # nothing waiting for this user any more
                    f.unlink(missing_ok=True)
        except OSError:
            log.exception("call queue not saved")

    def load(self, max_age_secs: float = RESTORE_MAX_AGE_SECS) -> dict[str, tuple[int, int]]:
        """After a restart: the saved calls come back, in order. Those saved more than max_age_secs ago are dropped
        (nobody expects a call so late). Returns {requester: (restored, dropped)}."""
        out: dict[str, tuple[int, int]] = {}
        if not self.store or not self.store.exists():
            return out
        for f in sorted(self.store.glob("*.json")):
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
                age = (datetime.now() - datetime.fromisoformat(rec["saved"])).total_seconds()
            except (OSError, ValueError, KeyError):
                continue
            fresh = age <= max_age_secs
            for i in rec.get("items", []):
                r = i.get("requester", "")
                kept, dropped = out.get(r, (0, 0))
                if fresh and not any(self._key(i) == self._key(w) for w in self._items):
                    self._items.append(i)
                    out[r] = (kept + 1, dropped)
                else:
                    out[r] = (kept, dropped + (0 if fresh else 1))
            if rec.get("out") and self._out is None:            # a call that was on: its result may still come
                self._out = rec["out"]
                self.requester = self._out.get("requester", "")
        self._touched = time.monotonic()
        self._save()
        return out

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
        self._save()
        return len(self._items)

    @staticmethod
    def _key(i: dict) -> tuple:
        return i["number"], (i.get("load") or {}).get("load_id"), i.get("requester"), i.get("stage", "call")

    def finished(self, booked: bool = False) -> int:
        """The call is over: the next number is wanted now. Booked: one load needs one truck, so the numbers waiting
        for the same load are dropped (not those for other loads). Returns how many were dropped."""
        out, self._out, self._touched = self._out, None, time.monotonic()
        n = 0
        if booked and out:
            keep = [i for i in self._items if self._key(i)[1:] != self._key(out)[1:]]
            n, self._items = len(self._items) - len(keep), keep
        self._save()
        return n

    def drop_load(self, load_id: str) -> int:
        """The waiting calls for one load (its chat was deleted). A call already on goes on."""
        keep = [i for i in self._items if (i.get("load") or {}).get("load_id") != load_id]
        n, self._items = len(self._items) - len(keep), keep
        self._save()
        return n

    def clear(self, phone: str | None = None) -> int:
        """Drops the waiting calls: one user's ("call stop"), or all. A call already on goes on."""
        if phone is None:
            n, self._items = len(self._items), []
        else:
            mine = self._user(phone)
            keep = [i for i in self._items if self._user(i.get("requester", "")) != mine]
            n, self._items = len(self._items) - len(keep), keep
        self._save()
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
        self._save()
        return {k: v for k, v in self._out.items() if k != "requester"}
