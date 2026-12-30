"""Chat questions the rules don't handle: the local model answers from the user's own deal data.

Hybrid rule (same as the phone calls): the Coordinator decides everything that moves money or state (quotes,
counters, bookings). This module only *explains*. It never sees the price band or ceiling, it can't change a
deal, and any number in its answer that is not in the data it was given throws the answer away.

    answer(co, phone, "mera load kahan tak pahuncha?") -> "Aapka Pune → Chennai load booked hai ..." | None

None means "not sure / model off / model made something up": the caller keeps its normal reply.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date
from collections import defaultdict, deque

from .hindi import normalize
from .llm import detect_language
from .owner_queries import QWORD, _hit

log = logging.getLogger(__name__)

HISTORY_TURNS = 6        # question/answer pairs remembered per user, in memory only
LOG_LINES = 6            # latest conversation lines of each deal shown to the model
MAX_DEALS = 5
_history: dict[str, deque] = defaultdict(lambda: deque(maxlen=HISTORY_TURNS))


def is_question(text: str) -> bool:
    low = normalize(text).strip()
    return "?" in text or _hit(low, text.lower(), QWORD) or _hit(low, text.lower(), ["status", "update", "batao", "bata"])


def build_context(co, phone: str, market: bool = False, load_ids: list[str] | None = None) -> dict:
    """Only what this user may see. Never the ceiling, other owners' offers or the shipper's limit. market: the market
    range of the user's own loads, for the fixed answers only (the quote already shows it); the model never gets it."""
    mine_load, mine_truck = [], []
    for d in co.deals.values():
        L = d.load
        if load_ids is not None and L.load_id not in load_ids:    # an app chat: only that chat's load
            continue
        base = {"route": f"{L.origin.title()} to {L.destination.title()}", "weight_tonnes": L.weight_tonnes,
                "truck_type": L.truck_type, "material": L.material, "pickup_date": L.pickup_date.isoformat(),
                "truck_size": ", ".join(x for x in (L.truck_size, L.truck_wheels, L.truck_feet) if x)}
        if L.phone == phone:
            booked = co.trucks.get(d.booked_truck) if d.booked_truck else None
            booked = ({"owner": booked.owner_name, "phone": booked.phone} if booked else       # booked on a call: by number
                      next(({"owner": a.get("name") or "the truck owner", "phone": a["number"]}
                            for a in getattr(d, "calls", []) if a["number"] == d.booked_truck), None))
            mine_load.append({**base, "load_id": L.load_id, "state": d.state, "agreed_price_inr": d.price,
                              **({"market_rate_inr": [d.band[0], d.band[2]] if d.band and d.band[0] else None}
                                 if market else {}),
                              "trucks_contacted": len(d.threads),
                              "booked_truck": booked,
                              "agreed": [{"owner": a.get("name") or "", "phone": a["number"], "price": a.get("price"),
                                          "label": a.get("label", "")}
                                         for a in getattr(d, "calls", []) if a.get("status") == "yes"],
                              "recent_messages": [e["text"] for e in d.log if e.get("role") == "shipper"][-LOG_LINES:]})
        for th in d.threads.values():
            if th.truck.phone == phone:
                mine_truck.append({**base, "load_id": L.load_id, "my_truck": th.truck.truck_id, "my_status": th.state,
                                   "offer_to_me_inr": th.offer, "booked_with_me": d.booked_truck == th.truck.truck_id,
                                   "recent_messages": [e["text"] for e in d.log if e.get("ref") == th.truck.truck_id][-LOG_LINES:]})
    return {"loads_I_posted": mine_load[-MAX_DEALS:], "loads_offered_to_my_trucks": mine_truck[-MAX_DEALS:]}


STATE_MEANING = {
    "new": "just received", "quoted": "price quoted, waiting for the shipper's reply",
    "searching": "looking for a truck, none booked yet", "need_approval": "waiting for the shipper to approve a price",
    "booked": "booked", "no_trucks": "no suitable truck nearby right now, the load stays active",
    "waiting_for_trucks": "no suitable truck nearby right now, the load stays active"}
THREAD_MEANING = {"open": "negotiation open", "accepted": "accepted", "rejected": "declined", "lost": "load went to another truck",
                  "over_cap": "price above what the shipper can pay"}


def _inr(x) -> str:
    return f"Rs {x:,.0f}" if isinstance(x, (int, float)) and x else "none yet"


def facts_text(ctx: dict) -> str:
    """The context as plain sentences: a small model copies sentences, it paraphrases JSON and then adds to it."""
    lines = []
    for d in ctx["loads_I_posted"]:
        t = (f"The user's load {d['load_id']}: {d['route']}, {d['weight_tonnes']} tonnes, {d['truck_type']} truck"
             f"{', truck size ' + d['truck_size'] if d.get('truck_size') else ''}, "
             f"material {d['material'] or 'not given'}, pickup {date.fromisoformat(d['pickup_date']):%d %b %Y}. "
             f"Status: {STATE_MEANING.get(d['state'], d['state'])}. Trucks contacted so far: {d['trucks_contacted']}. "
             f"Agreed price: {_inr(d['agreed_price_inr'])}.")
        if d["booked_truck"]:
            t += f" Booked truck owner: {d['booked_truck']['owner']}, phone {d['booked_truck']['phone']}."
        lines.append(t)
    for d in ctx["loads_offered_to_my_trucks"]:
        lines.append(f"A load offered to the user's truck {d['my_truck']}: {d['route']}, {d['weight_tonnes']} tonnes, "
                     f"material {d['material'] or 'not given'}, pickup {date.fromisoformat(d['pickup_date']):%d %b %Y}. "
                     f"Offer to the user: {_inr(d['offer_to_me_inr'])}. Status: "
                     f"{'booked with the user' if d['booked_with_me'] else THREAD_MEANING.get(d['my_status'], d['my_status'])}.")
    return "\n".join(lines) or "The user has no loads or offers on record yet."


# ---------------------------------------------------------------- exact answers (no model, nothing can be invented)
# keyword lists are matched on normalised text; first topics are the most specific. "kitne tonne" must not read as price.
TOPICS = [
    ("contacted", ["kitne truck", "kitne trucks", "how many trucks", "kitni gaadiyon", "kitni gaadi", "kitni gadi", "kitne gaadi", "how many truck", "trucks contacted", "kitno se baat"]),
    ("booked_truck", ["kaun sa truck book", "kiska truck", "driver", "truck owner", "owner ka", "who is the truck", "which truck", "truck ka number", "kiski gaadi"]),
    ("truck_size", ["truck size", "size of truck", "kitne wheel", "kitne chakke", "wheels", "wheeler", "kitne ton ka truck", "kaun si gaadi", "kitne feet"]),
    ("weight", ["tonne", "ton", "weight", "wajan", "vajan", "kitna maal"]),
    ("date", ["kab", "date", "when", "pickup", "loading kab", "tarikh"]),
    ("material", ["material", "kya maal", "what goods", "kya saman", "saman kya"]),
    ("route", ["kahan se", "kahan tak jana", "route", "from where", "where from", "where to"]),
    ("price", ["price", "rate", "bhada", "bhara", "kiraya", "paisa", "paise", "amount", "kitne mein", "kitne ka", "kitna lagega",
               "lagega", "cost", "charges", "kitne ka padega", "kitna padega"]),
    ("status", ["status", "kahan tak", "update", "pahuncha", "kya hua", "progress", "book hua", "book hui", "booked", "mila", "mil gaya", "result"]),
]

LINES = {
    "en": {
        "status": "Your {route} load ({weight} t) is {state}.",
        "price_none": "No price has been agreed for your {route} load yet.",
        "price_market": "No price agreed yet for your {route} load. The market rate now is {low} to {high}.",
        "price": "The agreed price for your {route} load is {price}.",
        "weight": "Your {route} load is {weight} tonnes.",
        "truck_size": "The truck size for your {route} load is {size}.",
        "truck_size_none": "No truck size was chosen for your {route} load.",
        "date": "Pickup for your {route} load is on {date}.",
        "material": "The material for your {route} load is {material}.",
        "material_none": "No material was given for your {route} load.",
        "route": "Your load goes from {origin} to {dest}.",
        "contacted": "{n} truck owner(s) have been contacted for your {route} load.",
        "booked_truck": "{owner} ({phone}) is booked for your {route} load.",
        "booked_none": "No truck is booked for your {route} load yet.",
        "agreed": "Said yes on the call: {said}. After our agent confirms, type e.g. confirmed T1 for the terms call.",
        "state_agreed": "waiting for your confirmation: truck owners said yes on the call",
        "t_status": "The {route} load offered to your truck {truck}: {state}.",
        "t_price": "The offer to you for the {route} load is {price}.",
        "t_price_none": "There is no offer to you for the {route} load yet.",
        "states": {"new": "just received", "quoted": "price quoted, waiting for your reply", "searching": "being matched with a truck, none booked yet",
                   "need_approval": "waiting for approval of a price", "booked": "booked",
                   "no_trucks": "waiting, no suitable truck nearby right now", "waiting_for_trucks": "waiting, no suitable truck nearby right now"},
        "t_states": {"open": "negotiation open", "accepted": "accepted", "rejected": "declined", "lost": "gone to another truck", "over_cap": "price too high for the shipper"},
        "booked_with_me": "booked with you",
    },
    "hinglish": {
        "status": "Aapka {route} ka load ({weight} ton) abhi {state}.",
        "price_none": "Aapke {route} load ka abhi koi price tay nahi hua hai.",
        "price_market": "Aapke {route} load ka price abhi tay nahi hua. Abhi market rate {low} se {high} hai.",
        "price": "Aapke {route} load ka tay hua price {price} hai.",
        "weight": "Aapka {route} load {weight} ton ka hai.",
        "truck_size": "Aapke {route} load ke liye truck size {size} hai.",
        "truck_size_none": "Aapke {route} load ke liye truck size nahi chuna gaya.",
        "date": "Aapke {route} load ki pickup {date} ko hai.",
        "material": "Aapke {route} load ka maal {material} hai.",
        "material_none": "Aapke {route} load ka maal bataya nahi gaya hai.",
        "route": "Aapka load {origin} se {dest} jayega.",
        "contacted": "Aapke {route} load ke liye {n} truck owner se baat hui hai.",
        "booked_truck": "Aapke {route} load ke liye {owner} ({phone}) book hain.",
        "booked_none": "Aapke {route} load ke liye abhi koi truck book nahi hua hai.",
        "agreed": "Call par haan bola: {said}. Agent confirm kare, phir terms call ke liye e.g. confirmed T1 likhiye.",
        "state_agreed": "aapke confirmation ka intezaar kar raha hai: truck owners ne call par haan bola hai",
        "t_status": "{route} ka load jo aapke truck {truck} ko offer hua: {state}.",
        "t_price": "{route} load ke liye aapko {price} ka offer hai.",
        "t_price_none": "{route} load ke liye abhi aapko koi offer nahi hai.",
        "states": {"new": "abhi mila hai", "quoted": "price bata diya gaya hai, aapke jawab ka intezaar hai", "searching": "truck se match ho raha hai, abhi koi truck book nahi hua",
                   "need_approval": "ek price ke approval ka intezaar hai", "booked": "book ho gaya hai",
                   "no_trucks": "intezaar mein hai, abhi paas mein koi suitable truck nahi", "waiting_for_trucks": "intezaar mein hai, abhi paas mein koi suitable truck nahi"},
        "t_states": {"open": "baat-cheet chal rahi hai", "accepted": "accept ho gaya", "rejected": "mana ho gaya", "lost": "load dusre truck ko chala gaya", "over_cap": "price shipper ke budget se zyada hai"},
        "booked_with_me": "aapke saath book ho gaya hai",
    },
}


# Not in the deal data: never answer these with the nearest topic ("payment kab milega" is not the pickup date).
NOT_IN_DATA = ["payment", "advance", "balance", "commission", "fee", "toll", "diesel", "detention", "unloading", "bilty",
               "insurance", "refund", "cancel", "paisa kab", "paise kab", "पेमेंट", "एडवांस", "कमीशन", "पैसा कब", "पैसे कब"]


def _topics(text: str) -> list[str]:
    low, raw = normalize(text).strip(), text.lower()
    if _hit(low, raw, NOT_IN_DATA):
        return []
    return [name for name, words in TOPICS if _hit(low, raw, words)]


def _pretty(x: float) -> str:
    return f"{x:g}"


def exact_answer(data: dict, text: str) -> str | None:
    """Answer the common questions straight from the deal data. None if the question is not one of them."""
    lang = detect_language(text)
    if lang == "en" and re.search(r"\b(mera|meri|mere|kahan|kaha|tak|kitna|kitne|kitni|kya|kab|hua|hui|pahuncha|batao|bata)\b", text.lower()):
        lang = "hinglish"                              # detect_language knows too few chat words
    if lang == "hi":                                   # Devanagari: no Hindi lines written yet, leave it to the model
        return None
    topics = _topics(text)
    if not topics:
        return None
    L = LINES["en" if lang == "en" else "hinglish"]
    out = []
    if data["loads_I_posted"]:
        d = data["loads_I_posted"][-1]
        route = d["route"].replace(" to ", " → ")
        price = f"₹{d['agreed_price_inr']:,.0f}" if d["agreed_price_inr"] else None
        state = L["state_agreed"] if d.get("agreed") and d["state"] != "booked" else L["states"].get(d["state"], d["state"])
        f = dict(route=route, weight=_pretty(d["weight_tonnes"]), state=state,
                 date=date.fromisoformat(d["pickup_date"]).strftime("%d %b %Y"), material=d["material"], n=d["trucks_contacted"],
                 origin=d["route"].split(" to ")[0], dest=d["route"].split(" to ")[-1], price=price)
        for t in topics[:3]:
            if t == "price":
                m = d.get("market_rate_inr")
                key = "price" if price else "price_market" if m else "price_none"
                out.append(L[key].format(**f, low=f"₹{m[0]:,.0f}" if m else "", high=f"₹{m[1]:,.0f}" if m else ""))
            elif t == "truck_size":
                out.append(L["truck_size" if d.get("truck_size") else "truck_size_none"].format(**f, size=d.get("truck_size", "")))
            elif t == "material":
                out.append(L["material" if (d["material"] or "").strip() else "material_none"].format(**f))
            elif t == "booked_truck":
                b = d["booked_truck"]
                out.append(L["booked_truck"].format(**f, **b) if b else L["booked_none"].format(**f))
            else:
                out.append(L[t].format(**f))
            if t in ("status", "booked_truck") and d.get("agreed") and d["state"] != "booked":
                said = ", ".join(" ".join(x for x in (a.get("label"), a["owner"], a["phone"]) if x)
                                 + (f" (₹{a['price']:,.0f})" if a.get("price") else "") for a in d["agreed"])
                out.append(L["agreed"].format(**f, said=said))
    elif data["loads_offered_to_my_trucks"]:
        d = data["loads_offered_to_my_trucks"][-1]
        route = d["route"].replace(" to ", " → ")
        offer = f"₹{d['offer_to_me_inr']:,.0f}" if d["offer_to_me_inr"] else None
        state = L["booked_with_me"] if d["booked_with_me"] else L["t_states"].get(d["my_status"], d["my_status"])
        f = dict(route=route, truck=d["my_truck"], state=state, price=offer, weight=_pretty(d["weight_tonnes"]),
                 date=date.fromisoformat(d["pickup_date"]).strftime("%d %b %Y"), material=d["material"],
                 origin=d["route"].split(" to ")[0], dest=d["route"].split(" to ")[-1])
        for t in topics[:3]:
            if t == "price":
                out.append(L["t_price" if offer else "t_price_none"].format(**f))
            elif t == "status":
                out.append(L["t_status"].format(**f))
            elif t in ("weight", "date", "route"):
                out.append(L[t].format(**f).replace("Your", "The").replace("your ", "the ").replace("Aapka", "Ye").replace("Aapke", "Is"))
    return " ".join(out) or None


# a question has to be about the user's own deals before the model gets to see it ("weather?" gets nothing)
ABOUT_DEALS = ["load", "truck", "gaadi", "gadi", "maal", "price", "rate", "bhada", "deal", "booking", "book", "status",
               "tonne", "ton", "pickup", "order", "trip", "driver", "owner", "payment", "advance", "fee", "commission",
               "लोड", "ट्रक", "गाडी", "माल", "भाड़ा", "भाडा", "रेट", "बुक", "स्टेटस"]
# Small talk never posts or books anything, so it may not say it did ("Your Mumbai to Delhi load is scheduled").
CLAIMS = re.compile(r"\b(scheduled|saved|posted|booked|confirmed|registered|your load is|your .{0,30} load)\b", re.I)
LEAKS = ["facts", "strict rules", "my rules", "strictly", "as per my instructions", "my instructions", "i am an ai", "language model"]


def _numbers(s: str) -> set[float]:
    out = set()
    for m in re.findall(r"\d[\d,]*\.?\d*", s):
        try:
            out.add(float(m.replace(",", "").rstrip(".")))
        except ValueError:
            pass
    return out


def numbers_ok(reply: str, *sources: str) -> bool:
    """Every figure in the reply must already be in the data, the question or the earlier chat."""
    allowed = set().union(*(_numbers(s) for s in sources)) if sources else set()
    return _numbers(reply) <= allowed


GREETING = re.compile(r"^\W*(hi+|hello+|hey+|hii+|helo|namaste|namaskar|hlo|good\s*(morning|afternoon|evening)|"
                      r"नमस्ते|नमस्कार|हैलो|हेलो|हाय)\b", re.I)
THANKS = re.compile(r"\b(thanks?|thank you|thx|shukriya|dhanyavad|dhanyawad|ok thanks|bye|धन्यवाद|शुक्रिया)\b", re.I)
HELLO_LINE = {
    "en": "Hello! I'm Tez Setu, your truck booking assistant. Tell me your load, e.g. 'Need truck Mumbai to Delhi 12 ton "
          "paint container tomorrow', or your empty truck, e.g. 'Gaadi khali 32ft at Bhiwandi'.",
    "hinglish": "Namaste! Main Tez Setu hoon, aapki truck booking assistant. Apna load batayiye, jaise 'Need truck Mumbai "
                "to Delhi 12 ton paint container tomorrow', ya khali gaadi, jaise 'Gaadi khali 32ft at Bhiwandi'.",
    "hi": "नमस्ते! मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। अपना लोड बताइए, जैसे 'Need truck Mumbai to Delhi 12 ton "
          "paint container tomorrow', या खाली गाड़ी, जैसे 'Gaadi khali 32ft at Bhiwandi'.",
}
BYE_LINE = {"en": "You're welcome! Message me any time you have a load or a truck.",
            "hinglish": "Koi baat nahi! Load ya gaadi ho to kabhi bhi message kijiye.",
            "hi": "कोई बात नहीं! लोड या गाड़ी हो तो कभी भी मैसेज कीजिए।"}
ONLY_FREIGHT = {"en": "I can only help with trucks and loads. " + HELLO_LINE["en"].split("! ", 1)[1],
                "hinglish": "Main sirf trucks aur loads mein madad kar sakti hoon. " + HELLO_LINE["hinglish"].split("! ", 1)[1],
                "hi": "मैं सिर्फ़ ट्रक और लोड में मदद कर सकती हूँ। " + HELLO_LINE["hi"].split("! ", 1)[1]}


def small_talk(co, phone: str, text: str) -> str:
    """Never empty: the model answers hi / thanks / off-topic; fixed lines if it is off, slow or says something odd."""
    lang = detect_language(text)
    if lang == "en" and re.search(r"\b(namaste|namaskar|shukriya|dhanyavad|dhanyawad|kaise|kya|aap|mera|hai|bhai|ji)\b", text.lower()):
        lang = "hinglish"
    fixed = (HELLO_LINE if GREETING.search(text) else BYE_LINE if THANKS.search(text) else ONLY_FREIGHT)[lang]
    if not co.llm.online:
        return fixed
    reply = co.llm.small_talk(text, list(_history[phone]))
    if not reply or any(w in reply.lower() for w in LEAKS) or not numbers_ok(reply, text, fixed) \
            or CLAIMS.search(reply):
        return fixed                                   # a number, a leaked prompt word or a made-up "load saved"
    _history[phone].append((text, reply))
    return reply


def answer(co, phone: str, text: str, load_ids: list[str] | None = None) -> str | None:
    data = build_context(co, phone, load_ids=load_ids)
    ctx = json.dumps(data, ensure_ascii=False, default=str)      # also the allowed-numbers source
    facts = facts_text(data)
    past = list(_history[phone])
    exact = exact_answer(build_context(co, phone, market=True, load_ids=load_ids), text)
    if exact:                                          # the common questions never reach the model
        _history[phone].append((text, exact))
        return exact
    if not _hit(normalize(text).strip(), text.lower(), ABOUT_DEALS):
        return small_talk(co, phone, text)             # "hi", "thanks", off-topic: a friendly line, never the error text
    if not co.llm.online:
        return None
    reply = co.llm.chat_answer(text, facts, past)
    if not reply or any(w in reply.lower() for w in LEAKS):
        return None
    if not numbers_ok(reply, ctx, facts, text, *(f"{q} {a}" for q, a in past)):
        log.warning("chat answer dropped: it had a number that is not in the data: %r", reply)
        return None
    _history[phone].append((text, reply))
    return reply
