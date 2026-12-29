"""The agents.

ShipperAgent side: takes the requirement, fills missing details, quotes an
open market range, gets approval for a ceiling, and reports the booking.

CarrierAgent side: offers the load to the best-matched truck owners, negotiates
inside the approved range, and confirms the first owner who agrees.

The Coordinator holds the state of every deal and decides. It is message-driven:
any channel (WhatsApp, SMS, IVR transcript, app) calls `inbound(...)` and sends
whatever lands in `outbox`.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import datetime

from .llm import LLM, classify_reply, detect_language, is_walkaway
from .matcher import Matcher
from .route_history import find_trucks_for_route, format_truck_list
from .schemas import Load, Truck, Match

PLATFORM_FEE_PCT = 2.5     # flat, disclosed to both sides; replaces the broker's hidden spread
PARALLEL_OFFERS = 3        # owners contacted at once for one load
MAX_ROUNDS = 3             # counter-offers per owner before a final figure
OVER_BAND_MAX = 1.3        # never ask the shipper to approve more than 1.3x the top of the market band (W1)
READBACK_TRIES = 2         # "₹X pakka?" is repeated at most this many times on an unclear answer
# Phone calls: one fixed price per load. The agent does not raise it when the owner asks for more (decided
# 19 Dec 2026, after call 20261219-ae57d9 where it went 65,600 -> 67,100 -> 73,900). Chat still negotiates.
FIXED_PRICE_VOICE = True
RATE_START_OFF = 0.05      # the call starts this much below the user's route rate, rounded to the nearest ₹10


def opening_from_rate(rate: float) -> int:
    """The first price said on the call for a user's route rate: 5% less, to the nearest ₹10 (half up).
    40,580 -> 38,551 -> 38,550;  40,585 -> 38,555.75 -> 38,560."""
    return int(rate * (1 - RATE_START_OFF) / 10 + 0.5) * 10


FIXED_PRICE_HOLDS = 2      # "the rate is fixed" is said at most this many times, then the call closes politely


@dataclass
class Message:
    to: str
    role: str        # shipper | carrier
    ref: str         # load_id or truck_id
    text: str
    at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))


@dataclass
class Thread:
    """One negotiation with one truck owner about one load."""
    match: Match
    truck: Truck
    lang: str = "hinglish"
    offer: float = 0
    round: int = 0
    last_ask: float | None = None
    walked: bool = False   # owner said no outright (not just "too low")
    pending: float | None = None   # price read back ("₹X pakka?"), waiting for a clear yes (W2)
    readbacks: int = 0
    approved: bool = False         # shipper already approved this owner's over-ceiling ask once (W1)
    asked_rate: bool = False       # after a plain "nahi" we asked "apna rate bata dijiye" once
    state: str = "open"   # open | accepted | rejected | lost | over_cap


@dataclass
class Deal:
    load: Load
    lang: str = "en"
    state: str = "new"           # new | quoted | searching | need_approval | booked | no_trucks
    band: tuple = (0, 0, 0)
    ceiling: float = 0
    candidates: list[Match] = field(default_factory=list)
    next_candidate: int = 0
    threads: dict[str, Thread] = field(default_factory=dict)
    booked_truck: str | None = None
    price: float | None = None
    log: list[dict] = field(default_factory=list)
    calls: list[dict] = field(default_factory=list)    # every owner called for it: {label T1.., number, name, truck_no, status, result, said, price, at, terms}


class Coordinator:
    def __init__(self, matcher: Matcher | None = None, llm: LLM | None = None):
        self.matcher = matcher or Matcher()
        self.llm = llm or LLM()
        self.trucks: dict[str, Truck] = {}
        self.deals: dict[str, Deal] = {}
        self.outbox: list[Message] = []
        self.truck_busy: dict[str, str] = {}   # truck_id -> load_id under live negotiation/booked
        self.voice_phones: set[str] = set()     # owners reached by phone call: their messages are spoken Hindi
        self.trace: list[dict] = []             # why each decision was taken (read by the call tracker; never used to decide)

    # ------------------------------------------------------------ helpers
    def _trace(self, step: str, **data):
        self.trace.append({"step": step, **data})

    def _send(self, to, role, ref, text, deal: Deal):
        m = Message(to, role, ref, text)
        self.outbox.append(m)
        deal.log.append({"dir": "out", "role": role, "ref": ref, "text": text, "at": m.at})

    def _say(self, key, lang, **facts):
        return self.llm.speak(key, lang, **facts)

    def _fee(self, price):
        return round(price * PLATFORM_FEE_PCT / 100, -1)

    def add_trucks(self, trucks: list[Truck]):
        for t in trucks:
            self.trucks[t.truck_id] = t

    def free_trucks(self):
        return [t for tid, t in self.trucks.items() if tid not in self.truck_busy]

    def update_truck_rating(self, phone: str, new_rating: float):
        """Update the rating of all trucks belonging to a phone number."""
        for t in self.trucks.values():
            if t.phone == phone:
                t.rating = round(max(1.0, min(5.0, new_rating)), 1)

    def find_booked_deal(self, phone: str) -> Deal | None:
        """Find the most recent booked deal involving this phone (as shipper or carrier)."""
        for deal in reversed(list(self.deals.values())):
            if deal.state != "booked":
                continue
            if deal.load.phone == phone:
                return deal
            for th in deal.threads.values():
                if th.truck.phone == phone and th.state == "accepted":
                    return deal
        return None

    # ------------------------------------------------------------ shipper side
    def post_load(self, load: Load, lang: str | None = None) -> Deal:
        deal = Deal(load=load, lang=lang or "en")
        self.deals[load.load_id] = deal
        low, fair, high, km = self.matcher.price.price(load.origin, load.destination, load.truck_type,
                                                       load.weight_tonnes, load.pickup_date)
        deal.band = (low, fair, high)
        deal.candidates = self.matcher.candidates(load, self.free_trucks(), k=12)
        self._trace("price_band", load=load.load_id, low=low, fair=fair, high=high, km=km,
                    source="ML price model" if getattr(self.matcher.price, "models", None) is not None
                    else "price formula (no trained model loaded)")
        # Ceiling: the route price the user gave (told to owners as it is, never more), else the top of the market band.
        deal.ceiling = load.budget_inr if load.budget_inr else high
        self._trace("ceiling", ceiling=deal.ceiling, budget=load.budget_inr,
                    why="the user's route price" if load.budget_inr else "top of market band")
        if not deal.candidates:
            deal.state = "no_trucks"
            msg = self._say("shipper_no_trucks", deal.lang)
            history = find_trucks_for_route(load.origin, load.destination, limit=10)
            if history:
                msg += "\n\nTrucks that have done this route before:\n" + format_truck_list(history)
            self._send(load.phone, "shipper", load.load_id, msg, deal)
            return deal
        deal.state = "quoted"
        self._send(load.phone, "shipper", load.load_id, self._say(
            "shipper_quote", deal.lang, origin=load.origin.title(), dest=load.destination.title(),
            weight=load.weight_tonnes, ttype=load.truck_type.replace("_", " "),
            date=load.pickup_date.strftime("%d %b"), low=low, high=high, fair=fair,
            fee_pct=PLATFORM_FEE_PCT, n=len(deal.candidates), ceiling=deal.ceiling), deal)
        if load.budget_inr and load.budget_inr < low:
            deal.log.append({"dir": "note", "text": f"Route price ₹{load.budget_inr:,.0f} is below the market low "
                                                   f"₹{low:,.0f}; owners may say no."})
        return deal

    def shipper_reply(self, load_id: str, text: str):
        deal = self.deals[load_id]
        deal.log.append({"dir": "in", "role": "shipper", "text": text})
        decision, amount = classify_reply(text)
        if deal.state == "quoted":
            if decision == "reject":
                deal.state = "cancelled"
                return
            if decision == "counter" and amount:          # shipper names his own ceiling
                deal.ceiling = max(amount, deal.band[0] * 0.95)
            deal.state = "searching"
            self._open_threads(deal)
        elif deal.state == "need_approval":
            best = self._best_over_cap(deal)
            if best and (decision == "accept" or (decision == "counter" and amount and amount >= best.last_ask)):
                # The owner must still say yes: offer him exactly his own ask.
                deal.ceiling = best.last_ask
                deal.state = "searching"
                best.approved = True                    # one approval per owner: a later higher ask is not re-offered
                best.state, best.offer = "open", best.last_ask
                best.round = MAX_ROUNDS
                self.truck_busy[best.truck.truck_id] = deal.load.load_id
                self._send(best.truck.phone, "carrier", best.truck.truck_id,
                           self._say("carrier_final", best.lang, price=best.offer), deal)
            else:
                deal.state = "waiting_for_trucks"

    # ------------------------------------------------------------ carrier side
    def _open_threads(self, deal: Deal):
        opened = 0
        while opened < PARALLEL_OFFERS and deal.next_candidate < len(deal.candidates):
            m = deal.candidates[deal.next_candidate]
            deal.next_candidate += 1
            if m.truck_id in self.truck_busy:
                continue
            truck = self.trucks[m.truck_id]
            lang = ("voice" if truck.phone in self.voice_phones
                    else detect_language(truck.notes) if truck.notes else "hinglish")
            th = Thread(match=m, truck=truck, lang=lang)
            # Opening offer: the user's own route price if he gave one (the ceiling may be lower: an owner's last agreed
            # price on this route), else the lower part of the market band. Never above the ceiling.
            given = deal.load.budget_inr
            th.offer = (min(opening_from_rate(given), round(deal.ceiling)) if given else
                        round(min(m.price_low_inr + 0.25 * (m.fair_price_inr - m.price_low_inr), deal.ceiling), -2))
            self._trace("opening_offer", truck=truck.truck_id, offer=th.offer,
                        rule="the user's route rate less 5%, to the nearest ₹10" if given
                        else "low + 25% of (fair - low), max ceiling",
                        accept_probability=round(m.accept_probability, 3),
                        accept_source="ML acceptance model" if getattr(self.matcher.accept, "model", None) is not None
                        else "acceptance formula (no trained model loaded)",
                        match_score=round(m.score, 3), reasons=m.reasons)
            deal.threads[truck.truck_id] = th
            self.truck_busy[truck.truck_id] = deal.load.load_id
            L = deal.load
            self._send(truck.phone, "carrier", truck.truck_id, self._say(
                "carrier_offer", th.lang, name=truck.owner_name.split()[0], vehicle=truck.vehicle_no or "aapki",
                origin=L.origin.title(), dest=L.destination.title(), weight=L.weight_tonnes,
                material=L.material, company=L.company, date=L.pickup_date.strftime("%d %b"), price=th.offer,
                terms="advance 80%, balance on POD" if L.payment_terms_days == 0
                else f"{L.payment_terms_days} days"), deal)
            opened += 1
        if opened == 0 and not any(t.state == "open" for t in deal.threads.values()):
            self._exhausted(deal)

    def _voice_with_rate(self, deal: Deal, th: Thread, truck_id: str, text: str, decision: str, ask,
                         by_model: bool = False) -> bool:
        """A call for a load with the user's own route rate (deal.ceiling). True if this reply was handled.
        Started 5% below the rate. A yes books our price; his own price up to the rate books at his price; no / more
        without a figure: his price is asked once; a price above the rate: "up to the rate, not more" once; after that
        another no or a higher price closes politely. Never above the rate."""
        cap = deal.ceiling
        told_max = th.offer >= cap
        book = (lambda price: self._confirm(deal, th, price)) if by_model else (lambda price: self._book(deal, th, price))
        # (the model may never book: a reply only it understood gets "₹X, पक्का?" first)
        if decision == "accept":
            price = ask if ask and ask <= th.offer else th.offer
            if not ask and not th.readbacks:                 # a bare "हाँ" may be someone near him: price said back once
                self._trace("rule", name="rate_yes_bare", why="yes without the price on a call",
                            action=f"ask once: {price:,.0f} में पक्का?")
                self._confirm(deal, th, price)
                return True
            self._trace("rule", name="rate_yes", why="yes with the price on a call", action=f"book {price:,.0f}")
            book(price)
            return True
        if decision == "counter" and ask:
            th.last_ask, th.round = ask, th.round + 1
            if ask <= cap:                                   # his price is within the user's rate: take it
                self._trace("rule", name="rate_his_price", why=f"owner asks {ask:,.0f} <= rate {cap:,.0f}",
                            action=f"book {ask:,.0f}")
                book(ask)
                return True
            if not told_max:                                 # above the rate: tell the most we can give, once
                th.offer = cap
                self._trace("rule", name="rate_upto", why=f"owner asks {ask:,.0f} > rate {cap:,.0f}",
                            action=f"offer the rate {cap:,.0f}, not more")
                self._send(th.truck.phone, "carrier", truck_id, self._say("carrier_upto", th.lang, price=cap), deal)
                return True
            self._trace("rule", name="rate_over", why=f"still asks {ask:,.0f} > rate {cap:,.0f}", action="close politely")
            th.walked = True
            self._close(deal, th, "rejected")
            return True
        if decision in ("reject", "counter"):                # no / wants more, no figure
            if not th.asked_rate and not told_max and not is_walkaway(text):
                th.asked_rate = True
                self._trace("rule", name="rate_ask_his", why=f"owner not agreeing ({decision}, no figure)",
                            action="ask what it will take")
                self._send(th.truck.phone, "carrier", truck_id, self._say("carrier_what_price", th.lang), deal)
                return True
            self._trace("rule", name="rate_no", why="no again / walk-away / no after the most we can give",
                        action="close politely")
            th.walked = True
            self._close(deal, th, "rejected")
            return True
        return False                                         # unclear: the usual handling (ask again, etc.)

    def carrier_reply(self, truck_id: str, text: str, reading: dict | None = None):
        """reading: the model's reading of an unclear reply, when the caller already has it (phone calls ask the
        model themselves, with a time limit). Then the model is not asked here."""
        load_id = self.truck_busy.get(truck_id)
        if not load_id:
            return
        deal = self.deals[load_id]
        th = deal.threads.get(truck_id)
        if not th or th.state != "open" or deal.state != "searching":
            return
        deal.log.append({"dir": "in", "role": "carrier", "ref": truck_id, "text": text})
        decision, ask = classify_reply(text)
        self._trace("understood", by="rules (classify_reply)", text=text, decision=decision, amount=ask)
        if decision == "unclear" and reading is None and self.llm.online:
            reading = self.llm.understand(text, "reply")
        by_model = False
        if decision == "unclear" and reading:
            j, by_model = reading, True
            decision, ask = j.get("decision", "unclear"), j.get("amount_inr")
            self._trace("understood", by="LLM", decision=decision, amount=ask, raw=j)
            if self.llm.local and th.pending is not None and decision == "accept":
                self._trace("guard", name="local_llm_readback", why="only the rules may confirm a read-back",
                            effect="treated as unclear")
                decision, ask = "unclear", None
        elif decision == "unclear":
            self._trace("llm_skipped", why="LLM not configured (offline)" if not self.llm.online else "model not used for this reply")
        self._trace("state_before", offer=th.offer, round=th.round, pending=th.pending, last_ask=th.last_ask,
                    ceiling=deal.ceiling, asked_rate=th.asked_rate)
        if th.pending is not None:                       # we asked "₹X pakka?": only a clear yes books
            price, th.pending = th.pending, None
            if decision == "accept" and (not ask or abs(ask - price) <= 0.005 * price):
                self._trace("rule", name="readback_yes", why=f"clear yes to read-back of {price:,.0f}", action="book")
                self._book(deal, th, price)
                return
            if decision == "unclear" and th.readbacks < READBACK_TRIES and th.lang != "voice":
                self._trace("rule", name="readback_unclear", why=f"unclear answer to read-back (try {th.readbacks + 1})",
                            action="read back again")
                self._confirm(deal, th, price, again=True)   # ask once more
                return
            if decision in ("reject", "unclear"):
                self._trace("rule", name="readback_no", why=f"{decision} to read-back: probably misheard",
                            action=f"restate our offer {th.offer:,.0f}")
                # "nahi" to the read-back: we probably misheard him. Restate our offer, don't close.
                self._send(th.truck.phone, "carrier", truck_id,
                           self._say("carrier_counter", th.lang, price=th.offer), deal)
                return
            # a new figure ("nahi, 65" or "haan 50"): fall through and negotiate on it
        if ask and ask < 0.5 * th.offer:
            self._trace("guard", name="far_below_offer", why=f"{ask:,.0f} < half our offer {th.offer:,.0f}",
                        effect="treated as unclear")
            decision, ask = "unclear", None             # far below our own offer: misheard or a difference, ask again
        if decision == "accept" and ask and ask > th.offer:
            self._trace("guard", name="accept_above_offer", why=f"'yes' with {ask:,.0f} > our offer {th.offer:,.0f}",
                        effect="treated as counter")
            decision = "counter"                        # "50 chalega" against our 45: he is asking 50, not agreeing to 45
        if FIXED_PRICE_VOICE and th.lang == "voice" and deal.load.budget_inr:
            if self._voice_with_rate(deal, th, truck_id, text, decision, ask, by_model):
                return
        if FIXED_PRICE_VOICE and th.lang == "voice":
            # One question on a call: the offer ends "कन्फ़र्म कीजिए". A yes the rules heard books at once, and so does
            # the owner's own lower figure; our agent calls him back for the details. Only a yes guessed by the
            # model is asked once more ("₹X, पक्का?"), because the model may never book.
            if decision == "accept" and not by_model:
                price = ask if ask and ask <= th.offer else th.offer
                if not ask and not th.readbacks:         # a bare "हाँ" may be someone near him: price said back once
                    self._trace("rule", name="voice_yes_bare", why="yes without the price on a call",
                                action=f"ask once: {price:,.0f} में पक्का?")
                    self._confirm(deal, th, price)
                    return
                self._trace("rule", name="voice_yes", why="yes with the price on a call", action=f"book {price:,.0f}")
                self._book(deal, th, price)
                return
            if decision == "counter" and ask and ask <= th.offer and not by_model:
                self._trace("rule", name="voice_lower_ask", why=f"owner asks {ask:,.0f} <= our offer {th.offer:,.0f}",
                            action=f"book {ask:,.0f}")
                self._book(deal, th, ask)
                return
            if decision == "reject":                     # no: close politely, we call again for another load
                self._trace("rule", name="fixed_price_no", why="owner said no; price is fixed on calls",
                            action="close politely")
                th.walked = True
                self._close(deal, th, "rejected")
                return
            if decision == "counter" and not (ask and ask <= th.offer):
                th.last_ask = ask or th.last_ask
                th.round += 1
                if th.round > FIXED_PRICE_HOLDS:
                    self._trace("rule", name="fixed_price_over", why=f"asked for more {th.round} times", action="close")
                    th.walked = True                     # don't ask the shipper to pay more for this owner
                    self._close(deal, th, "rejected")
                    return
                self._trace("rule", name="fixed_price_hold", why=f"owner wants more ({ask or 'no figure'}); price is "
                            f"fixed on calls", action=f"hold {th.offer:,.0f} (time {th.round} of {FIXED_PRICE_HOLDS})")
                self._send(th.truck.phone, "carrier", truck_id,
                           self._say("carrier_fixed" if th.round == 1 else "carrier_fixed_last", th.lang,
                                     price=th.offer), deal)
                return
        if decision == "accept":
            self._trace("rule", name="accept", why="owner agreed", action="read back price before booking")
            self._confirm(deal, th, ask if ask and ask <= th.offer else th.offer)
            return
        if decision == "reject":
            if not th.asked_rate and not is_walkaway(text):
                # A plain "nahi" is often "nahi, itne mein nahi hoga" cut short: ask for his rate, don't close.
                self._trace("rule", name="plain_no", why="plain 'nahi', first time", action="ask the owner's rate")
                th.asked_rate = True
                self._send(th.truck.phone, "carrier", truck_id, self._say("carrier_ask_rate", th.lang), deal)
                return
            self._trace("rule", name="reject", why="walk-away words" if is_walkaway(text) else "second 'nahi'",
                        action="close politely")
            th.walked = True
            self._close(deal, th, "rejected")
            return
        if decision == "counter" and ask:
            th.last_ask = ask
            th.round += 1
            if ask <= th.offer:                         # asked for less than offered: take it, honestly
                self._trace("rule", name="ask_below_offer", why=f"ask {ask:,.0f} <= our offer {th.offer:,.0f}",
                            action=f"read back {ask:,.0f}")
                self._confirm(deal, th, ask)
                return
            if ask <= deal.ceiling and (ask - th.offer) / ask < 0.015:
                self._trace("rule", name="small_gap", why=f"gap {(ask - th.offer) / ask:.1%} < 1.5%",
                            action=f"read back {ask:,.0f}")
                self._confirm(deal, th, ask)                # gap under 1.5%: not worth another round
                return
            if th.round > MAX_ROUNDS:                    # final figure already given and refused
                self._trace("rule", name="rounds_over", why=f"round {th.round} > {MAX_ROUNDS}", action="close")
                self._close(deal, th, "rejected")
                return
            if th.round == MAX_ROUNDS:
                if ask <= deal.ceiling:
                    self._trace("rule", name="last_round_within_ceiling",
                                why=f"last round, ask {ask:,.0f} <= ceiling {deal.ceiling:,.0f}", action=f"read back {ask:,.0f}")
                    self._confirm(deal, th, ask)
                    return
                self._trace("rule", name="final_offer", why=f"last round, ask {ask:,.0f} > ceiling {deal.ceiling:,.0f}",
                            action=f"final offer = ceiling {round(deal.ceiling, -2):,.0f}")
                th.offer = round(deal.ceiling, -2)
                self._send(th.truck.phone, "carrier", truck_id,
                           self._say("carrier_final", th.lang, price=th.offer), deal)
                return
            # Concede part of the gap; concede less early (Boulware-style), more later.
            share = [0.35, 0.55, 0.8][min(th.round - 1, 2)]
            new = th.offer + share * (min(ask, deal.ceiling) - th.offer)
            self._trace("rule", name="concede", why=f"ask {ask:,.0f} > offer {th.offer:,.0f}, round {th.round}",
                        action=f"move {share:.0%} of the gap (capped at ceiling {deal.ceiling:,.0f}) -> "
                               f"{round(min(new, deal.ceiling), -2):,.0f}")
            th.offer = round(min(new, deal.ceiling), -2)
            self._send(th.truck.phone, "carrier", truck_id,
                       self._say("carrier_counter", th.lang, price=th.offer), deal)
            return
        # unclear: repeat the offer once
        self._trace("rule", name="unclear", why="no clear yes/no/price", action=f"repeat our offer {th.offer:,.0f}")
        self._send(th.truck.phone, "carrier", truck_id,
                   self._say("carrier_counter", th.lang, price=th.offer), deal)

    # ------------------------------------------------------------ outcomes
    def _close(self, deal: Deal, th: Thread, state: str):
        th.state = "over_cap" if (state == "rejected" and th.last_ask and th.last_ask > deal.ceiling) else state
        self.truck_busy.pop(th.truck.truck_id, None)
        if th.state in ("rejected", "over_cap"):
            self._send(th.truck.phone, "carrier", th.truck.truck_id, self._say("carrier_closed", th.lang), deal)
        if deal.state == "searching" and not any(t.state == "open" for t in deal.threads.values()):
            self._open_threads(deal)

    def _best_over_cap(self, deal: Deal):
        limit = OVER_BAND_MAX * deal.band[2]
        asks = [t for t in deal.threads.values()
                if t.last_ask and not t.walked and not t.approved and t.state in ("over_cap", "rejected")
                and t.last_ask <= limit and t.truck.truck_id not in self.truck_busy]
        return min(asks, key=lambda t: t.last_ask) if asks else None

    def _exhausted(self, deal: Deal):
        best = self._best_over_cap(deal)
        if best:
            deal.state = "need_approval"
            self._send(deal.load.phone, "shipper", deal.load.load_id, self._say(
                "shipper_need_more", deal.lang, ceiling=deal.ceiling, ask=best.last_ask), deal)
        else:
            deal.state = "no_trucks"
            msg = self._say("shipper_no_trucks", deal.lang)
            history = find_trucks_for_route(deal.load.origin, deal.load.destination, limit=10)
            if history:
                msg += "\n\nTrucks that have done this route before:\n" + format_truck_list(history)
            self._send(deal.load.phone, "shipper", deal.load.load_id, msg, deal)

    def _confirm(self, deal: Deal, th: Thread, price: float, again: bool = False):
        """Read the price back before booking: "₹48,000 pakka?" A booking needs a clear yes to this (W2)."""
        th.pending, th.readbacks = price, (th.readbacks + 1 if again else 1)
        self._send(th.truck.phone, "carrier", th.truck.truck_id,
                   self._say("carrier_readback", th.lang, price=price), deal)

    def _book(self, deal: Deal, th: Thread, price: float):
        if deal.state == "booked":
            return
        deal.state, deal.booked_truck, deal.price = "booked", th.truck.truck_id, price
        th.state = "accepted"
        self.truck_busy[th.truck.truck_id] = deal.load.load_id
        L, t = deal.load, th.truck
        self._send(t.phone, "carrier", t.truck_id, self._say(
            "carrier_confirmed", th.lang, origin=L.origin.title(), dest=L.destination.title(), price=price,
            date=L.pickup_date.strftime("%d %b"), shipper=L.shipper_name, phone=L.phone), deal)
        self._send(L.phone, "shipper", L.load_id, self._say(
            "shipper_booked", deal.lang, vehicle=t.vehicle_no or t.truck_id, owner=t.owner_name,
            rating=t.rating, origin=L.origin.title(), dest=L.destination.title(), price=price,
            fee=self._fee(price)), deal)
        for other in deal.threads.values():
            if other is not th and other.state == "open":
                other.state = "lost"
                self.truck_busy.pop(other.truck.truck_id, None)
                self._send(other.truck.phone, "carrier", other.truck.truck_id,
                           self._say("carrier_lost", other.lang), deal)

    # ------------------------------------------------------------ single entry for channels
    def inbound(self, phone: str, text: str):
        """Route a message from any channel by sender phone number."""
        for tid, t in self.trucks.items():
            if t.phone == phone and tid in self.truck_busy:
                return self.carrier_reply(tid, text)
        for lid, d in self.deals.items():
            if d.load.phone == phone and d.state in ("quoted", "need_approval"):
                return self.shipper_reply(lid, text)
        return None

    def retry_waiting(self, new_trucks: list[Truck] | None = None):
        """Call when fresh trucks arrive: re-run search for loads that found nothing earlier."""
        self.add_trucks(new_trucks or [])
        for deal in self.deals.values():
            if deal.state in ("no_trucks", "waiting_for_trucks"):
                fresh = [m for m in self.matcher.candidates(deal.load, self.free_trucks(), k=12)
                         if m.truck_id not in deal.threads]
                if fresh:
                    deal.candidates, deal.next_candidate, deal.state = fresh, 0, "searching"
                    self._open_threads(deal)

    def drain(self):
        out, self.outbox = self.outbox, []
        return out
