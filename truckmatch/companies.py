"""What each company wants, applied to its loads, and the per-company record in docs/companies/<name>.md.

    rules("Berger")                       -> the company's standing requirements (empty dict for a company with none)
    log_load(deal)                        -> one row in the company's md for each load posted for it
    alert_if_big_truck(load, phone, text) -> a truck owner named a truck size the company wants flagged:
                                             written to logs/field_executive_alerts.jsonl for the field executive team

Standing requirements are also written out in the md files, in words, so the business can read and correct them.
Nothing here decides a price.
"""
from __future__ import annotations

import json
import logging
import re
import threading
from datetime import date, datetime
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs" / "companies"
ALERTS = ROOT / "logs" / "field_executive_alerts.jsonl"
_lock = threading.Lock()

LABOUR_WORDS = ["hamali", "unloading", "unload", "loading kharcha", "loading ka", "labour", "labor", "majdoori", "majduri",
                "हमाली", "अनलोडिंग", "लेबर", "लोडिंग का", "लोडिंग खर्चा", "मजदूरी"]
HALTING_WORDS = ["halting", "haulting", "halt", "detention", "हॉल्टिंग", "हाल्टिंग", "होल्टिंग", "डिटेंशन", "रुकाई"]
LOADING_WORDS = ["loading", "unloading", "लोडिंग", "अनलोडिंग"]
DURATION_WORDS = ["din", "दिन", "time", "टाइम", "der", "देर", "samay", "समय"]      # "kitne din lagenge", not "kitna lagega"
MUNSHI_WORDS = ["munshiyana", "munsiyana", "munshi", "munsi", "mushiyana", "मुंशियाना", "मुंशी", "मुंसी", "मुनशियाना"]

# What each company wants. "standing" / "brief" / "to_confirm" are for the company's md (people read and correct them).
# "numbers" are the figures the agent says; "voice" maps an owner's question on a call to a line in llm.T["voice"].
# Only what the brief says plainly is spoken. Unclear points are in "to_confirm" and the agent does not say them.
RULES = {
    "berger": {
        "goods": "paint and putty",
        "truck_type": "open_body",
        "alert_tonnes": [30],
        "truck_sizes": {"tonnes": [9, 18, 25], "wheels": (12, 14), "types": ["open_body"], "ask": "q_have_truck_berger"},
        "numbers": {"labour": 200},
        "voice": {"details": [(LABOUR_WORDS, "q_labour")]},
        "standing": [
            "Goods: paint and putty.",
            "Truck: open body. 25 ton in general; also 9 ton, 18 ton and 12-14 wheeler.",
            "Truck size is checked on the first call: only a 9, 18 or 25 ton or 12-14 wheel open body goes on (a 30 ton is "
            "not taken and is passed to the field executive team).",
            "Truck prices are revised every 6 months (rate sheet not recorded here yet).",
            "If a 30 ton truck comes up in the conversation with a truck owner, update the field executive team "
            "(logs/field_executive_alerts.jsonl).",
            "Loading and unloading: ₹200 per ton, both. The agent says this when an owner asks.",
        ],
        "brief": ["truck with open body paint and putty both 25 TON IN GENERAL", "# 9TON 18TON AND 12 - 14 WHEEL",
                  "Berger truck prices in every 6 month",
                  "If found 30 ton truck in conversation with the truck owner then update our field executive team",
                  "200 rs per ton loading and unloading both"],
        "to_confirm": ["₹200 per ton for loading and unloading: who pays whom? The agent says only that it is fixed."],
        "second_call": {
            "groups": [
                {"en": ["The driver gives ₹300 to the field executive: ₹25 for the field executive and ₹275 for Rolling Radius.",
                        "If the floor is damaged a flat platform is needed: 5-6 plywood at ₹250 each, bought by the driver."],
                 "hi": "ड्राइवर को फ़ील्ड एक्ज़ीक्यूटिव को तीन सौ रुपये देने होंगे। इसमें पच्चीस रुपये फ़ील्ड एक्ज़ीक्यूटिव के और दो सौ पचहत्तर रुपये रोलिंग रेडियस के होंगे। "
                       "अगर फ़्लोर ख़राब हो, तो फ़्लैट प्लेटफ़ॉर्म चाहिए। उसके लिए पाँच-छह प्लाईवुड लगेंगे, दो सौ पचास रुपये का एक, जो ड्राइवर ख़रीदेगा।"},
                {"en": ["Safety shoes (₹100) and a safety helmet (₹100) must be bought.",
                        "₹500 daala charge during unloading."],
                 "hi": "सेफ़्टी शूज़ सौ रुपये के और सेफ़्टी हेलमेट सौ रुपये का ख़रीदना होगा। अनलोडिंग के समय पाँच सौ रुपये डाला चार्ज लगेगा।"},
                {"en": ["Original driving licence, RC and Aadhaar card, physical or DigiLocker. No photo, no photocopy.",
                        "TDS certificate: a photo or a print, either is fine.",
                        "The vehicle must be insured, the loan EMI paid properly (no defaulter), no document expired.",
                        "No intoxication."],
                 "hi": "ओरिजिनल ड्राइविंग लाइसेंस, आरसी और आधार कार्ड चाहिए, फ़िज़िकल या डिजिलॉकर में। फ़ोटो या फ़ोटोकॉपी नहीं चलेगी। "
                       "टीडीएस सर्टिफ़िकेट की फ़ोटो या प्रिंट, कुछ भी चलेगा। गाड़ी का इंश्योरेंस होना चाहिए, लोन की ईएमआई सही चल रही हो, डिफ़ॉल्टर न हों, "
                       "और कोई भी काग़ज़ एक्सपायर नहीं होना चाहिए। नशा बिल्कुल नहीं चलेगा।"},
                {"en": ["Payment: 80% and 20%.",
                        "About 6 hours once inside the factory, the same for unloading. After 24 hours, ₹1200 halting from Rolling Radius."],
                 "hi": "पेमेंट अस्सी प्रतिशत और बीस प्रतिशत में होगा। फ़ैक्ट्री के अंदर जाने के बाद लोडिंग में करीब छह घंटे लग सकते हैं, अनलोडिंग में भी इतने ही। "
                       "चौबीस घंटे से ज़्यादा लगे तो बारह सौ रुपये हॉल्टिंग रोलिंग रेडियस देगा।"},
                {"en": ["The driver must be at the loading point himself; it is his responsibility and he signs.",
                        "No driving and no vehicle movement during loading and unloading. A stopper must be used."],
                 "hi": "लोडिंग पॉइंट पर ड्राइवर को ख़ुद मौजूद रहना है, ये उसकी ज़िम्मेदारी है, और उसे साइन करना होगा। "
                       "लोडिंग और अनलोडिंग के समय गाड़ी नहीं चलानी है, गाड़ी हिलानी नहीं है। स्टॉपर ज़रूर लगाना है।"},
                {"en": ["₹5000 penalty if the load is not covered properly with tarpaulin.",
                        "Cash for food, diesel or other expenses can be asked for."],
                 "hi": "तिरपाल से माल ठीक से नहीं ढका गया, तो पाँच हज़ार रुपये की पेनल्टी लगेगी। खाने, डीज़ल या दूसरे ख़र्च के लिए कैश चाहिए हो तो माँग सकते हैं।"},
            ],
            "brief": ['Second call', '', '300 rs givein by the truck driver to field executive ( rolling radius) ( 300 = 25 to field exectutive + 275 rolling radius)', 'flat platform is needed in case of Floor damage ( 250Rs per plyboard 5-6 plywood if damage ) purchased by the truck driver on return 200 per plywood will be return to the main owner', 'Need to purchase safty shoes 100rs', 'safty helmet 100rs', '500rs daala charge during unloading', '', 'precautions', 'original driving licences and RC and Addhar card physical or digilocker (no photo no photocopy)', 'no intoxication by rolling radius field excutive', 'TDS certicfication photo print any can work for proof', 'insurence needed for that vehicle', 'loan emi should be proper not a defaulter', 'no expiration of any documents', '80%-20% payment', '', '*****', 'It might need 6hours when entered inside factory same for the unloading and if they take more then 24 hours then 1200 rs as haulting charge by rolling radius', '', 'driver should be present in front of loading point its his responsablity he needs to sign it', '', 'Do not drive when loading and unloading vehicle movement is not aloowed and this will be given by driver or vehicle owner', 'need to use stoper while loading  and unloading', '', 'penelty whiole covering the load using tirpal 5000 penelty if not done propely', 'if you need cash for food other expences or deseal ask for it'],
            "to_confirm": [
                "Plywood: \"on return 200 per plywood will be return to the main owner\". Who gets the ₹200, the driver or the owner? Not said on the call until confirmed.",
                "Who pays the ₹500 daala charge at unloading? Read as the driver; the call says only that it is charged.",
                "\"no intoxication by rolling radius field executive\": read as no intoxication for the driver. Confirm.",
                "80%-20% payment: when is each part paid? Not said on the call.",
                "Halting ₹1200 after 24 hours: one time, or for each day after that? The call does not say \"per day\".",
                "\"vehicle movement is not allowed and this will be given by driver or vehicle owner\": what is given (a signed note?) is not said on the call.",
                "These terms and the first call disagree for Raydean (safety gear, who loads). They are read only on Berger bookings.",
                "The first call says ₹200 per ton for loading and unloading. Is that the same as the ₹500 daala charge, or a different charge?",
            ],
        },
    },
    "raydean": {
        "truck_type": "open_body",
        "truck_sizes": {"feet_range": (17, 40), "types": ["open_body"], "ask": "q_have_truck_raydean"},
        "numbers": {"halting": 1500, "hours": 24},
        "voice": {"truck": "q_truck_radian",
                  "details": [(MUNSHI_WORDS, "q_munshiyana"), (HALTING_WORDS, "q_halting"),
                              (LOADING_WORDS, "q_load_days_radian", DURATION_WORDS)]},
        "standing": [
            "Truck: open daala, half or full body, 17 to 40 feet.",
            "Truck size is checked on the first call: an owner who names a size outside 17 to 40 feet, or a closed truck, is not taken.",
            "No munshiyana. The agent says so when an owner asks.",
            "Loading and unloading can take 2 to 4 days. After 24 hours, halting of ₹1500 is given. The agent says this "
            "when an owner asks about halting.",
            "The driver goes to the entry office and makes the entry there; the timing starts from the entry.",
            "Bilty is made after that.",
            "No loading / unloading by the truck owner; it is done by Raydean's transporter (see 'To confirm').",
            "No safety shoes / safety gear needed (see 'To confirm').",
        ],
        "brief": ["need open daala half or full body", "need to add 17 to 40 feet", "", "no munsiyana", "no loading unloading",
                  "no shoes and safty needed", "need to go to entry office and go the entry there then the timing will start",
                  "# can take 2-4 days in loading and unloading can will give 1500 rs haulting after 24 hours",
                  "loading and unloading by the rolling radius (transporter)", "then billty"],
        "to_confirm": [
            "\"no loading unloading\" and \"loading and unloading by the rolling radius (transporter)\": read as: the truck "
            "owner does not load or unload, Raydean's transporter does. Confirm. The agent says nothing about it until then.",
            "\"no shoes and safty needed\": read as: safety shoes and gear are not required. Confirm. Not said on calls.",
            "Halting ₹1500 after 24 hours: one time, or for each day after that? The agent does not say \"per day\".",
            "17 to 40 feet is the length of the truck body.",
        ],
    },
    "bajrang-wire": {
        "truck_type": "open_body",
        "truck_sizes": {"tonnes_range": (10, 40), "types": ["open_body"], "ask": "q_have_truck_bajrang"},
        "numbers": {"halting": 1500},
        "voice": {"truck": "q_truck_bajrang", "truck_size": "q_truck_bajrang",
                  "details": [(HALTING_WORDS, "q_halting_bajrang"), (LOADING_WORDS, "q_load_days_bajrang", DURATION_WORDS)]},
        "standing": [
            "Truck: open body, 10 to 40 ton.",
            "Truck size is checked on the first call: an owner who names a size outside 10 to 40 ton, or a closed truck, is not taken.",
            "Loading and unloading take 1 to 2 days. The agent says this when an owner asks how long it takes.",
            "Halting: ₹1500. The agent says only this (see 'To confirm').",
        ],
        "brief": ["Bajrang wires", "open body 10ton - 40 ton", "loading unloading 1-2 days", "1500 haulting"],
        "to_confirm": [
            "Halting ₹1500: after how many hours, and for each day or one time? The brief does not say, so the agent says "
            "neither.",
            "\"10ton - 40 ton\" is read as the size of the truck wanted.",
            "No goods are set for Bajrang Wire loads (the brief names none). Say if they are always wire.",
        ],
    },
}


def slug(company: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (company or "").lower()).strip("-")
    return "raydean" if s == "radian" else s                # the old spelling


def rules(company: str) -> dict:
    return RULES.get(slug(company), {})


# ---------------------------------------------------------------- applying the requirements
def apply_defaults(load: dict) -> dict:
    """A load going out on a call, with the company's usual goods filled in when none were given."""
    r = rules(load.get("company", ""))
    if r.get("goods") and (load.get("material") or "general").strip().lower() in ("", "general", "none", "na", "n/a"):
        return {**load, "material": r["goods"]}
    return load


def labour_per_ton(company: str) -> int | None:
    return rules(company).get("numbers", {}).get("labour")


def voice_key(company: str, intent: str, text: str) -> str | None:
    """The company's own spoken answer (a key of llm.T["voice"]) to what the owner asked, or None: the usual answer.
        Raydean, "कौन सा ट्रक चाहिए"            -> q_truck_radian
        Raydean, "मुंशियाना लगेगा क्या"           -> q_munshiyana
        Berger, "हमाली कौन देगा"                -> q_labour"""
    v, low = rules(company).get("voice", {}), (text or "").lower()
    if intent in ("truck", "truck_size") and v.get(intent):
        return v[intent]
    if intent == "other_detail":
        for words, key, *also in v.get("details", []):                  # also: a second list that must hit too
            if any(w in low for w in words) and all(any(w in low for w in a) for a in also):
                return key
    return None


def spoken_numbers(company: str) -> dict:
    """The company's figures in Hindi words, ready for a template: {"halting": "पंद्रह सौ", "hours": "चौबीस"}."""
    from .hindi import amount_to_hindi_words
    return {k: amount_to_hindi_words(v, rupaye=False) for k, v in rules(company).get("numbers", {}).items()}


# ---------------------------------------------------------------- truck size: does the owner have the truck wanted?
_UNIT_WORDS = {"tonnes": "ton tons tonne tonnes tan t mt टन टन्न",
               "feet": "feet ft foot fut फीट फुट फ़ुट",
               "wheels": "wheel wheels wheeler wheelers chakka chakke chakki व्हील व्हीलर चक्का चक्के चक्की"}
_CLOSED = ["container", "कंटेनर", "trailer", "ट्रेलर", "tanker", "टैंकर", "reefer", "रेफर", "tipper", "टिपर", "closed", "बंद", "lcv", "छोटा हाथी"]
_OPEN = ["open", "ओपन", "khula", "खुला", "daala", "dala", "डाला", "डाले"]


def sizes_in(text: str) -> list[tuple[float, str]]:
    """[(25.0, "tonnes"), (12.0, "wheels")] for "25 टन" / "पच्चीस ton" / "बारह चक्के": a number followed by a unit."""
    from .hindi import _key, _num, normalize, tokens
    units = {_key(normalize(w)): dim for dim, ws in _UNIT_WORDS.items() for w in ws.split()}
    toks, out = tokens(text), []
    for i, t in enumerate(toks[:-1]):
        n, dim = _num(t), units.get(_key(toks[i + 1]))
        if n is not None and dim:
            out.append((n, dim))
    return out


def _fits(r: dict, value: float, dim: str) -> bool | None:
    """Does a stated size fit the company's? None: the company has no rule for that unit."""
    if dim == "tonnes" and "tonnes" in r:
        return any(abs(value - t) < 0.01 for t in r["tonnes"])
    if dim == "tonnes" and "tonnes_range" in r:
        return r["tonnes_range"][0] <= value <= r["tonnes_range"][1]
    if dim == "feet" and "feet_range" in r:
        return r["feet_range"][0] <= value <= r["feet_range"][1]
    if dim == "wheels" and "wheels" in r:
        return r["wheels"][0] <= value <= r["wheels"][1]
    return None


def truck_ask_key(company: str) -> str:
    """The line that asks the owner if he has the truck: the company's own, or the usual one from the load."""
    return rules(company).get("truck_sizes", {}).get("ask", "q_have_truck")


def truck_verdict(company: str, text: str, decision: str | None = None, asked: bool = False) -> str | None:
    """What the owner said about his truck: "fits", "nofit", or None (nothing clear: ask).
    A size or type he names is checked against the company's. A plain yes / no counts only once the question was asked."""
    r = rules(company).get("truck_sizes", {})
    low = (text or "").lower()
    if any(w in low for w in ("पता नहीं", "नहीं पता", "pata nahi", "nahi pata", "maloom nahi", "मालूम नहीं")):
        return None                                          # "I don't know" is not a no
    if r.get("types") and any(w in low for w in _CLOSED) and not any(w in low for w in _OPEN):
        return "nofit"                                       # a container / trailer for an open-body company
    checked = [f for v, dim in sizes_in(text) if (f := _fits(r, v, dim)) is not None] if r else []
    if checked:
        return "fits" if all(checked) else "nofit"
    if asked and decision == "accept":
        return "fits"
    if asked and decision == "reject":
        return "nofit"
    return None


def asks_labour(text: str) -> bool:
    low = (text or "").lower()
    return any(w in low for w in LABOUR_WORDS)


# ---------------------------------------------------------------- "30 ton truck": tell the field executive team
_TON = r"(?:ton|tons|tonne|tonnes|tan|mt|mtn|t|टन|टर्न|टंड|टन्न)"
_NUM = {30: r"(?:30|३०|thirty|tees|तीस)"}


def mentioned_tonnes(company: str, text: str) -> int | None:
    """The flagged truck size (e.g. 30) if the text names a truck of that many tons, else None."""
    for n in rules(company).get("alert_tonnes", []):
        if re.search(rf"(?<![\d.])\s*{_NUM.get(n, str(n))}\s*[- ]?\s*{_TON}(?![a-zA-Z])", text or "", re.I):
            return n
    return None


def alert_if_big_truck(load, phone: str, text: str, source: str) -> bool:
    """Record a flagged truck size for the field executive team, once per load and truck owner. True if recorded.
    This only writes the alert: nobody is messaged until a channel for the field team is connected."""
    n = mentioned_tonnes(getattr(load, "company", ""), text)
    if not n:
        return False
    row = {"at": datetime.now().isoformat(timespec="seconds"), "company": load.company, "load_id": load.load_id,
           "route": f"{load.origin.title()} -> {load.destination.title()}", "truck_owner_phone": phone,
           "tonnes": n, "source": source, "said": (text or "")[:200]}
    with _lock:
        ALERTS.parent.mkdir(parents=True, exist_ok=True)
        if ALERTS.exists() and any(
                (j := _json(line)) and j.get("load_id") == load.load_id and j.get("truck_owner_phone") == phone
                for line in ALERTS.read_text(encoding="utf-8").splitlines()):
            return False
        with ALERTS.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    log.info("field executive team: %s ton truck named by %s on %s load %s", n, phone, load.company, load.load_id)
    return True


def _json(line: str):
    try:
        return json.loads(line)
    except ValueError:
        return None


# ---------------------------------------------------------------- the per-company md
HEAD = "## Load requirements log"
TABLE = ("| Date | Load | Route | Weight | Truck | Goods | Pickup | Posted by |\n"
         "|---|---|---|---|---|---|---|---|\n")


def form_defaults(company: str) -> dict:
    """What the load form starts with for this company: {"goods": ..., "truck_type": ...} (only what the company set)."""
    r = rules(company)
    return {k: r[k] for k in ("goods", "truck_type") if r.get(k)}


def second_call_groups(company: str) -> list[str]:
    """What the agent reads on the second (booking) call, in parts: the company's terms in Hindi. [] = none recorded."""
    return [g["hi"] for g in rules(company).get("second_call", {}).get("groups", [])]


def _standing(company: str) -> str:
    r = rules(company)
    if not r:
        return "_No standing requirements recorded yet. Add them here as bullet points._\n"
    out = [f"- {x}" for x in r.get("standing", [])]
    if r.get("brief"):
        out += ["", "### The brief as received (2026-12-28)", "", "```", *r["brief"], "```"]
    if r.get("to_confirm"):
        out += ["", "### To confirm", ""] + [f"- {x}" for x in r["to_confirm"]]
    sc = r.get("second_call")
    if sc:
        out += ["", "## Second call: the terms read before the booking is confirmed", "",
                "Typed as `book <number>` in the chat. The agent reads these in parts, asks \"ठीक है?\" after each part and a final "
                "yes at the end. Only a clear yes goes on; a no, or two answers it cannot follow, ends the call and a person calls.", ""]
        for n, g in enumerate(sc["groups"], 1):
            out += [f"{n}. " + " ".join(g["en"])]
        out += ["", "### The second-call brief as received (2026-12-28)", "", "```", *sc["brief"], "```", "",
                "### Second call: to confirm", ""] + [f"- {x}" for x in sc["to_confirm"]]
    return "\n".join(out) + "\n"


def sync_standing(company: str) -> Path:
    """Rewrite the "Standing requirements" part of the company's md from RULES. The load log below it is kept."""
    p = ensure_md(company)
    with _lock:
        text = p.read_text(encoding="utf-8")
        a, b = text.index("## Standing requirements"), text.index(HEAD)
        p.write_text(text[:a] + "## Standing requirements\n\n" + _standing(company) + "\n" + text[b:], encoding="utf-8")
    return p


def md_path(company: str) -> Path:
    return DOCS / f"{slug(company)}.md"


def ensure_md(company: str) -> Path:
    """The company's md, created with its standing requirements if it is not there yet."""
    p = md_path(company)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"# {company}\n\n## Standing requirements\n\n{_standing(company)}\n{HEAD}\n\n"
                     "One row for each load posted for this company, written when the company was set on the load.\n\n"
                     + TABLE, encoding="utf-8")
    return p


def log_load(deal) -> bool:
    """Append the load as one row in its company's md, once. True if a row was added."""
    L = deal.load
    if not L.company:
        return False
    cell = lambda x: str(x).replace("|", "/").replace("\n", " ").strip() or "-"
    with _lock:
        p = ensure_md(L.company)
        text = p.read_text(encoding="utf-8")
        if f"| {L.load_id} |" in text:
            return False
        row = "| " + " | ".join(cell(x) for x in (
            date.today().isoformat(), L.load_id, f"{L.origin.title()} → {L.destination.title()}",
            f"{L.weight_tonnes:g} t", L.truck_type.replace("_", " "), L.material,
            L.pickup_date.strftime("%d %b %Y"), L.shipper_name)) + " |\n"
        p.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
        with p.open("a", encoding="utf-8") as f:
            f.write(row)
    return True
