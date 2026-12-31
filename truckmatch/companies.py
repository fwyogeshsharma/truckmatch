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
SAFETY_WORDS = ["safety", "safty", "shoes", "helmet", "सेफ्टी", "सेफ़्टी", "शूज", "शूज़", "हेलमेट", "जूते"]
MUNSHI_WORDS = ["munshiyana", "munsiyana", "munshi", "munsi", "mushiyana", "मुंशियाना", "मुंशी", "मुंसी", "मुनशियाना"]

# Wheels and tonnes of an Indian open truck (payload), from the freight sites FR8 and TruckGuru: a 6-wheeler carries 7-10 t,
# a 10-wheeler 16-20 t, a 12-wheeler 21-25 t, a 14-wheeler 26-31 t (it varies by model). The nominal figure is the one a
# company says in tonnes: Berger's "9 ton, 18 ton, 25 ton" are the 6, 10 and 12 wheelers.
WHEEL_TONNES = {6: 9, 10: 18, 12: 25, 14: 30}

# What each company wants. "standing" / "brief" / "to_confirm" are for the company's md (people read and correct them).
# "numbers" are the figures the agent says; "voice" maps an owner's question on a call to a line in llm.T["voice"].
# Only what the brief says plainly is spoken. Unclear points are in "to_confirm" and the agent does not say them.
RULES = {
    "berger": {
        "goods": "paint and putty",
        "truck_type": "open_body",
        "alert_tonnes": [30],
        "default_size": "25 ton",                     # the usual truck: "25 TON IN GENERAL" (brief); the user may say yes to it
        "truck_sizes": {"tonnes": [9, 18, 25, 30], "wheels": [6, 10, 12, 14], "types": ["open_body"], "ask": "q_have_truck_berger",
                        "options": ["9 ton", "18 ton", "25 ton", "30 ton", "12 wheel", "14 wheel"]},
        "numbers": {"labour": 200},
        "voice": {"payment": "q_payment_berger", "details": [(LABOUR_WORDS, "q_labour")]},
        "standing": [
            "Goods: paint and putty.",
            "Default load values: paint and putty, open body, 25 ton. If the load is the same, the user says yes and the call "
            "goes; the form starts with these and the chat offers them (the truck ton is always required).",
            "Truck: open body. 25 ton in general; also 9 ton, 18 ton and 12-14 wheeler.",
            "Truck size is checked on the first call: only a 9 ton (6 wheel), 18 ton (10 wheel), 25 ton (12 wheel), 30 ton or "
            "14 wheel open body goes on. A 30 ton is needed sometimes, so it is taken, and the field executive team is told.",
            "Truck size is also asked for every load (form, chat, and again before a call) and must be one of those.",
            "Confirmed by Berger: 6 wheel = 9 ton, 10 wheel = 18 ton, 12 wheel = 25 ton (14 wheel = about 30 ton).",
            "On the first call the agent says the size the load needs and asks the owner how many ton and how many wheels his "
            "truck is; if it is right it tells him the goods and the weight, then the price.",
            "Truck prices are revised every 6 months (rate sheet not recorded here yet).",
            "If a 30 ton truck comes up in the conversation with a truck owner, update the field executive team: the "
            "load provider's chat gets a message with the owner's phone number (also logs/field_executive_alerts.jsonl).",
            "Only a truck named as 30 ton alerts the team; a 14 wheel is accepted as a normal Berger truck and does not (confirmed by Berger).",
            "Loading and unloading: ₹200 per ton, both, paid by Rolling Radius. When an owner asks, the agent says Rolling Radius pays it. No amount is said on a call: when an owner asks, the first call says our agent will call and tell it; the second call asks him to call our agent again.",
        ],
        "brief": ["truck with open body paint and putty both 25 TON IN GENERAL", "# 9TON 18TON AND 12 - 14 WHEEL",
                  "Berger truck prices in every 6 month",
                  "If found 30 ton truck in conversation with the truck owner then update our field executive team",
                  "200 rs per ton loading and unloading both"],
        "to_confirm": [],
        "second_call": {
            # The amounts are read with the terms (decided 2026-12-30). "where_hi": where the gear and plywood are found.
            "amounts": True,
            # "pay_hi": the payment (the last part, and again when he asks how he is paid).
            "pay_hi": "पेमेंट दो हिस्सों में होगा: अस्सी प्रतिशत एडवांस, और बाक़ी बीस प्रतिशत, बुकिंग कंपनी को पीओडी और डैमेज रिपोर्ट मिलने के दस से पंद्रह दिन बाद। इनमें से कोई एक भी न हो, तो बीस प्रतिशत में और दिन लग सकते हैं।",
            "where_hi": "सेफ़्टी शूज़, हेलमेट और प्लाईवुड लोकल दुकानों पर मिल जाते हैं। कोई दिक्कत हो तो हमारे एजेंट से बात कर लीजिए।",
            "groups": [
                {"en": ["The driver gives the booking company's agent the munshiyana, ₹300.",
                        "If the floor is damaged a flat platform is needed: 5-6 plywood. Plywood can be rented or bought (₹200 to ₹300 each "
                        "if bought; on return ₹200 per plywood goes to the owner), from local vendors; if there is a problem, ask our agent."],
                 "hi": "ड्राइवर को बुकिंग कंपनी के एजेंट को तीन सौ रुपये मुंशियाना देना होगा। अगर फ़्लोर ख़राब हो, तो फ़्लैट प्लेटफ़ॉर्म चाहिए, उसके लिए पाँच-छह प्लाईवुड लगेंगे। "
                       "प्लाईवुड किराए पर भी मिलती है और ख़रीद भी सकते हैं। ख़रीदने पर एक प्लाईवुड दो सौ से तीन सौ रुपये के बीच मिलेगी, और वापसी पर हर प्लाईवुड के दो सौ रुपये मालिक को मिलेंगे। "
                       "प्लाईवुड लोकल दुकानों पर मिल जाती है, कोई दिक्कत हो तो हमारे एजेंट से बात कर लीजिए।"},
                {"en": ["Safety shoes (₹100) and a safety helmet (₹100) must be bought, from local shops.",
                        "Daala charge ₹500, taken by the labour at the end of loading."],
                 "hi": "सौ रुपये के सेफ़्टी शूज़ और सौ रुपये का सेफ़्टी हेलमेट ख़रीदना होगा, ये लोकल दुकानों पर मिल जाते हैं। लोडिंग के आख़िर में लेबर पाँच सौ रुपये डाला चार्ज लेगी।"},
                {"en": ["Original driving licence, RC and Aadhaar card, physical or DigiLocker. No photo, no photocopy.",
                        "The RC owner's PAN card and a cancelled cheque.",
                        "TDS certificate: a photo or a print, either is fine.",
                        "The vehicle must be insured, the loan EMI paid properly (no defaulter), no document expired.",
                        "No intoxication: the driver must not carry it and must not have taken it, and the booking company's agent checks."],
                 "hi": "ओरिजिनल ड्राइविंग लाइसेंस, आरसी और आधार कार्ड चाहिए, फ़िज़िकल या डिजिलॉकर में। फ़ोटो या फ़ोटोकॉपी नहीं चलेगी। "
                       "आरसी मालिक का पैन कार्ड और कैंसल चेक भी चाहिए। "
                       "टीडीएस सर्टिफ़िकेट की फ़ोटो या प्रिंट, कुछ भी चलेगा। गाड़ी का इंश्योरेंस होना चाहिए, लोन की ईएमआई सही चल रही हो, डिफ़ॉल्टर न हों, "
                       "और कोई भी काग़ज़ एक्सपायर नहीं होना चाहिए। ड्राइवर के पास कोई नशा नहीं होना चाहिए और उसने नशा किया भी नहीं होना चाहिए। बुकिंग कंपनी का एजेंट इसकी जाँच करेगा।"},
                {"en": ["About 6 hours once inside the factory, the same for unloading.",
                        "No halting charge for the first 24 hours after the vehicle is inside the plant; after that ₹1200 per day halting from the booking company."],
                 "hi": "फ़ैक्ट्री के अंदर जाने के बाद लोडिंग में करीब छह घंटे लग सकते हैं, अनलोडिंग में भी इतने ही। "
                       "गाड़ी प्लांट के अंदर पहुँचने के बाद पहले चौबीस घंटे का कोई हॉल्टिंग चार्ज नहीं है। उसके बाद बुकिंग कंपनी की तरफ़ से हर दिन के बारह सौ रुपये हॉल्टिंग मिलेगा।"},
                {"en": ["The driver must be at the loading point himself; it is his responsibility and he signs.",
                        "No driving and no vehicle movement during loading and unloading. A stopper must be used.",
                        "If the vehicle moves and the material is harmed, the damage cost is paid by the driver or the vehicle owner."],
                 "hi": "लोडिंग पॉइंट पर ड्राइवर को ख़ुद मौजूद रहना है, ये उसकी ज़िम्मेदारी है, और उसे साइन करना होगा। "
                       "लोडिंग और अनलोडिंग के समय गाड़ी नहीं चलानी है, गाड़ी हिलानी नहीं है। स्टॉपर ज़रूर लगाना है। अगर गाड़ी हिली और माल को नुकसान हुआ, तो नुकसान का पैसा ड्राइवर या गाड़ी मालिक देगा।"},
                {"en": ["A ₹5000 penalty if the load is not covered properly with tarpaulin.",
                        "Cash for food, diesel or other expenses can be asked for."],
                 "hi": "तिरपाल से माल ठीक से नहीं ढका गया तो पाँच हज़ार रुपये पेनल्टी लगेगी। खाने, डीज़ल या दूसरे ख़र्चे के लिए कैश माँगा जा सकता है।"},
                {"en": ["Payment: 80% advance; the 20% is "
                        "paid 10-15 days after the booking company receives the POD and the damage report; if one is missing, it can take longer."],
                 "hi": "पेमेंट दो हिस्सों में होगा: अस्सी प्रतिशत एडवांस, और बाक़ी बीस प्रतिशत, बुकिंग कंपनी को पीओडी और डैमेज रिपोर्ट मिलने के दस से पंद्रह दिन बाद। इनमें से कोई एक भी न हो, तो बीस प्रतिशत में और दिन लग सकते हैं।"},
            ],
            "brief": ['Second call', '', '300 rs givein by the truck driver to field executive ( rolling radius) ( 300 = 25 to field exectutive + 275 rolling radius)', 'flat platform is needed in case of Floor damage ( 250Rs per plyboard 5-6 plywood if damage ) purchased by the truck driver on return 200 per plywood will be return to the main owner', 'Need to purchase safty shoes 100rs', 'safty helmet 100rs', '500rs daala charge during unloading', '', 'precautions', 'original driving licences and RC and Addhar card physical or digilocker (no photo no photocopy)', 'no intoxication by rolling radius field excutive', 'TDS certicfication photo print any can work for proof', 'insurence needed for that vehicle', 'loan emi should be proper not a defaulter', 'no expiration of any documents', '80%-20% payment', '', '*****', 'It might need 6hours when entered inside factory same for the unloading and if they take more then 24 hours then 1200 rs as haulting charge by rolling radius', '', 'driver should be present in front of loading point its his responsablity he needs to sign it', '', 'Do not drive when loading and unloading vehicle movement is not aloowed and this will be given by driver or vehicle owner', 'need to use stoper while loading  and unloading', '', 'penelty whiole covering the load using tirpal 5000 penelty if not done propely', 'if you need cash for food other expences or deseal ask for it'],
            "to_confirm": [],
        },
    },
    "raydean": {
        "truck_type": "open_body",
        "truck_sizes": {"feet_range": (17, 40), "types": ["open_body"], "ask": "q_have_truck_raydean",
                        "options": ["17 feet", "19 feet", "20 feet", "22 feet", "24 feet", "32 feet", "40 feet"]},
        "numbers": {"halting": 1500, "hours": 24},
        "voice": {"truck": "q_truck_radian",
                  "details": [(MUNSHI_WORDS, "q_munshiyana"), (HALTING_WORDS, "q_halting"),
                              (LOADING_WORDS, "q_load_days_radian", DURATION_WORDS),
                              (LABOUR_WORDS, "q_loading_radian"), (SAFETY_WORDS, "q_safety_radian")]},
        "second_call": {
            "amounts": True,                    # the amounts are said (decided 2026-12-31)
            "groups": [
                {"en": ["Loading and unloading can take 2 to 4 days.",
                        "No halting charge for the first 24 hours after the vehicle reaches the plant; after that ₹1500 per day."],
                 "hi": "लोडिंग और अनलोडिंग में दो से चार दिन लग सकते हैं। गाड़ी प्लांट पहुँचने के बाद पहले चौबीस घंटे का कोई हॉल्टिंग नहीं है, "
                       "उसके बाद हर दिन के पंद्रह सौ रुपये हॉल्टिंग मिलेगा।"},
            ],
        },
        "standing": [
            "Second call (book <number>): the agent tells the owner that loading and unloading can take 2 to 4 days and the halting "
            "(none for 24 hours, then ₹1500 per day), then asks the final yes. Berger's terms do not apply here; more terms are added only when decided for Raydean.",
            "Truck: open daala, half or full body, 17 to 40 feet.",
            "Truck size is checked on the first call: an owner who names a size outside 17 to 40 feet, or a closed truck, is not taken.",
            "Truck size is also asked for every load (form, chat, and again before a call) and must be 17 to 40 feet. "
            "It is the length of the truck body: the load provider picks it in the form's Body length (feet) box or tells it in the chat.",
            "On the first call the agent says the size the load needs and asks the owner how many feet his truck is; if it is "
            "right it tells him the goods and the weight, then the price.",
            "No munshiyana. The agent says so when an owner asks.",
            "Loading and unloading can take 2 to 4 days. Halting: no charge for the first 24 hours after the vehicle reaches the "
            "plant; after that ₹1500 per day. When an owner asks about halting, the agent says it is paid after 24 hours. The first call says no amount (our agent will call and tell it); the second call says ₹1500 per day.",
            "The driver goes to the entry office and makes the entry there; the timing starts from the entry.",
            "Bilty is made after that.",
            "No loading / unloading charges are given by Raydean: it is all done by the plant. The agent says so when an owner asks.",
            "No safety shoes or safety gear are needed. The agent says so when an owner asks.",
        ],
        "brief": ["need open daala half or full body", "need to add 17 to 40 feet", "", "no munsiyana", "no loading unloading",
                  "no shoes and safty needed", "need to go to entry office and go the entry there then the timing will start",
                  "# can take 2-4 days in loading and unloading can will give 1500 rs haulting after 24 hours",
                  "loading and unloading by the rolling radius (transporter)", "then billty"],
        "to_confirm": [],
    },
    "bajrang-wire": {
        "truck_type": "open_body",
        "truck_sizes": {"tonnes_range": (10, 40), "types": ["open_body"], "ask": "q_have_truck_bajrang",
                        "options": ["10 ton", "15 ton", "20 ton", "25 ton", "30 ton", "35 ton", "40 ton"]},
        "numbers": {"halting": 1500, "hours": 24},
        "voice": {"truck": "q_truck_bajrang", "truck_size": "q_truck_bajrang",
                  "details": [(HALTING_WORDS, "q_halting_bajrang"), (LOADING_WORDS, "q_load_days_bajrang", DURATION_WORDS)]},
        "standing": [
            "Second call (book <number>): no terms of its own yet, so it only asks for the final yes. Berger's terms do not apply here; terms are added only when decided for this company.",
            "Truck: open body, 10 to 40 ton (the size of the truck).",
            "Goods are not always wire and none is set by default: the load provider says the goods (and the truck size) before "
            "the call, in the form or the chat. If they are missing, the agent asks before calling.",
            "Truck size is checked on the first call: an owner who names a size outside 10 to 40 ton, or a closed truck, is not taken.",
            "Truck size is also asked for every load (form, chat, and again before a call) and must be 10 to 40 ton.",
            "On the first call the agent says the size the load needs and asks the owner how many ton and how many wheels his "
            "truck is; if it is right it tells him the goods and the weight, then the price.",
            "Loading takes 1 to 2 days and unloading takes 1 to 2 days. The agent says this when an owner asks how long it takes.",
            "Halting: ₹1500 per day after 24 hours. When an owner asks about halting, the agent says it is paid after 24 hours. No amount is said on a call: when an owner asks, the first call says our agent will call and tell it; the second call asks him to call our agent again.",
        ],
        "brief": ["Bajrang wires", "open body 10ton - 40 ton", "loading unloading 1-2 days", "1500 haulting"],
        "to_confirm": [],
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
    if intent in ("truck", "truck_size", "payment") and v.get(intent):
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
    # The ears hear "टन की" as "टंकी" (tanker) and "टन" as "टंग": "नौ टंकी गाड़ी है" is a 9 ton truck.
    text = re.sub(r"(?<![\u0900-\u097f])टंकी(?![\u0900-\u097f])", "टन की", text or "")
    text = re.sub(r"(?<![\u0900-\u097f])टंग(?![\u0900-\u097f])", "टन", text)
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
        return any(abs(value - w) < 0.01 for w in r["wheels"])
    return None


_UNIT_NAME = {"tonnes": "ton", "feet": "feet", "wheels": "wheel"}
_TRUCK_WORDS = {"truck", "gaadi", "gadi", "vehicle", "body", "open", "trailer", "गाड़ी", "गाडी", "ट्रक", "ओपन", "बॉडी"}


def has_size_rule(company: str) -> bool:
    return bool(rules(company).get("truck_sizes", {}).get("options"))


def size_options(company: str) -> list[str]:
    """The truck sizes a load for this company can ask for ([] = the company has no size rule)."""
    return list(rules(company).get("truck_sizes", {}).get("options", []))


GENERIC_SIZES = {"ton": [f"{t} ton" for t in (5, 9, 10, 12, 15, 18, 20, 25, 30, 35, 40)],
                 "wheel": [f"{w} wheel" for w in (6, 10, 12, 14, 16, 18)],
                 "feet": [f"{f} feet" for f in (17, 19, 20, 22, 24, 32, 40)]}


def size_groups(company: str) -> dict:
    """The form has the same three boxes for every company: ton, wheels, feet. The user picks each. A company's rule
    narrows the list of a box (Berger: 9, 18, 25 ton) and says which box must be filled ("need": any one of them);
    a box the company has no rule for keeps the usual list and is optional. "links" is the same truck said both ways
    ("25 ton" <-> "12 wheel"): a pair that does not match is not allowed."""
    r = rules(company).get("truck_sizes", {})
    opts = r.get("options", [])
    ton = ([f"{t:g} ton" for t in r["tonnes"]] if "tonnes" in r else [o for o in opts if o.endswith(" ton")]) or GENERIC_SIZES["ton"]
    wheel = ([f"{w} wheel" for w in r["wheels"]] if "wheels" in r else
             [w for w in GENERIC_SIZES["wheel"] if "tonnes_range" not in r or w != "6 wheel"])
    feet = [o for o in opts if o.endswith(" feet")] or GENERIC_SIZES["feet"]
    need = (["ton", "wheel"] if "tonnes" in r else ["ton"] if "tonnes_range" in r else ["feet"] if "feet_range" in r else [])
    links = {}
    for w, t in WHEEL_TONNES.items():
        links[f"{t} ton"], links[f"{w} wheel"] = f"{w} wheel", f"{t} ton"
    return {"ton": ton, "wheel": wheel, "feet": feet, "need": need, "links": links}


def primary_size(company: str, ton: str = "", wheels: str = "", feet: str = "") -> str:
    """The one size the company's rule is checked on: feet for a company that counts in feet, else tons, else wheels."""
    r = rules(company).get("truck_sizes", {})
    order = [feet, ton, wheels] if "feet_range" in r else [ton, wheels, feet]
    return next((x for x in order if x), "")


def pair_mismatch(ton: str, wheels: str) -> bool:
    """True for "25 ton" with "10 wheel": the two boxes say different trucks (a 10 wheeler is the 18 ton one)."""
    t, w = sizes_in(ton), sizes_in(wheels)
    return bool(t and w and _nominal(w[0][0], "wheels") is not None and abs(_nominal(w[0][0], "wheels") - t[0][0]) > 0.01
                and t[0][0] in WHEEL_TONNES.values())


def requested_size(load) -> str:
    """Every size the load asks for, said together: "25 ton, 12 wheel"."""
    return ", ".join(x for x in (load.truck_size, load.truck_wheels, load.truck_feet) if x)


def size_note(company: str) -> str:
    """"9 ton, 18 ton, 25 ton or 12-14 wheel" for the chat."""
    r = rules(company).get("truck_sizes", {})
    if "tonnes" in r:
        wheels = {t: w for w, t in WHEEL_TONNES.items() if w in r.get("wheels", [])}        # 9 ton is the 6 wheeler ...
        parts = [f"{t:g} ton ({wheels[t]} wheel)" if t in wheels else f"{t:g} ton" for t in r["tonnes"]]
        parts += [f"{w} wheel" for w in r.get("wheels", []) if WHEEL_TONNES.get(w) not in r["tonnes"]]
    elif "tonnes_range" in r:
        parts = [f"{r['tonnes_range'][0]} to {r['tonnes_range'][1]} ton"]
    elif "feet_range" in r:
        parts = [f"{r['feet_range'][0]} to {r['feet_range'][1]} feet"]
    else:
        return ""
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " or " + parts[-1]


def _spec(v: float, dim: str) -> str:
    return f"{v:g} {_UNIT_NAME[dim]}"


def size_ok(company: str, size: str) -> bool:
    """True if the load's truck size is one the company takes. A company with no size rule takes any."""
    r = rules(company).get("truck_sizes", {})
    if not r.get("options"):
        return True
    found = sizes_in(size or "")
    return bool(found) and all(_fits(r, v, dim) for v, dim in found)


def pick_size(company: str, text: str) -> tuple[str | None, bool]:
    """(size, looked_like_one). "2" is the 2nd option, "18 ton" / "14 wheel" / "20 feet" are read as said, and a bare
    "18" is read in the unit the company's sizes fit ("12" for Berger is 12 wheel). size None: not one the company takes."""
    r = rules(company).get("truck_sizes", {})
    opts = r.get("options", [])
    t = " ".join((text or "").lower().split()).strip(" .!")
    m = re.fullmatch(r"(?:no\.?|number|option|#)?\s*([1-9])", t)
    if m and int(m.group(1)) <= len(opts):
        return opts[int(m.group(1)) - 1], True
    found = sizes_in(t)
    if not found:
        m = re.fullmatch(r"(\d+(?:\.\d+)?)", t)
        if m:
            v = float(m.group(1))
            found = [(v, dim) for dim in ("tonnes", "wheels", "feet") if _fits(r, v, dim)][:1] or [(v, "tonnes")]
        else:
            from .hindi import _num, tokens
            toks = tokens(t)
            n = _num(toks[0]) if len(toks) == 1 else None            # "अठारह" alone
            if n is not None:
                found = [(n, dim) for dim in ("tonnes", "wheels", "feet") if _fits(r, n, dim)][:1] or [(n, "tonnes")]
    if not found:
        return None, False
    v, dim = found[0]
    return (_spec(v, dim) if _fits(r, v, dim) else None), True


def size_in_request(text: str) -> str:
    """A truck size said in a load posting: "14 wheel", "20 feet", or "25 ton truck" (a tonne figure counts only when it
    is followed by truck / gaadi / body: otherwise it is the weight of the goods)."""
    from .hindi import _key, _num, normalize, tokens
    toks = tokens(text)
    words = {_key(normalize(w)) for w in _TRUCK_WORDS}
    for v, dim in sizes_in(text):
        if dim != "tonnes":
            return _spec(v, dim)
    units = {_key(normalize(w)) for w in _UNIT_WORDS["tonnes"].split()}
    for i, t in enumerate(toks[:-2]):
        if _num(t) is not None and _key(toks[i + 1]) in units and _key(toks[i + 2]) in words:
            return _spec(_num(t), "tonnes")
    return ""


_TON_FIGURE = re.compile(r"(\d+(?:\.\d+)?)\s*(tons?|tonnes?|t|mt|kg)\b", re.I)
_TRUCK_AFTER = re.compile(r"\s*(?:ka|ki|ke|wala|wali|wale)?\s*(?:trucks?|gaadi|gadi|gaddi|vehicle|trailer|lorry|गाड़ी|गाडी|ट्रक)\b", re.I)
_GOODS_AFTER = re.compile(r"\s*(?:ka|ki|ke)?\s*(?:material|maal|mal|goods|saman|samaan|load|weight|wajan|vajan|माल|सामान)\b", re.I)
_TRUCK_BEFORE = re.compile(r"\b(?:(?:truck|gaadi|gadi|vehicle)\s+)?size\s*(?:is|hai|of|:|-|=)?\s*$", re.I)
_GOODS_BEFORE = re.compile(r"\b(?:material|maal|goods|saman|samaan|load|weight|wajan|vajan)\s*(?:weight|wajan)?\s*(?:is|hai|of|:|-|=)?\s*$", re.I)


def ton_figures(text: str) -> list[tuple[float, str | None]]:
    """Each ton figure in a message and what it names: "goods" ("12 ton maal", "weight 12 ton", "500 kg"), "truck"
    ("25 ton truck", "25 ton ki gaadi", "truck size 25 ton") or None (just "12 ton": it could be either)."""
    out = []
    for m in _TON_FIGURE.finditer(text or ""):
        v, unit = float(m.group(1)), m.group(2).lower()
        if unit == "kg":
            out.append((v / 1000, "goods"))
            continue
        after, before = text[m.end():m.end() + 25], text[max(0, m.start() - 30):m.start()]
        out.append((v, "truck" if _TRUCK_AFTER.match(after) else "goods" if _GOODS_AFTER.match(after) or _goods_name_after(after)
                    else "truck" if _TRUCK_BEFORE.search(before) else "goods" if _GOODS_BEFORE.search(before) else None))
    return out


def _goods_name_after(after: str) -> bool:
    """"12 ton paint", "12 ton cement": a goods name right after the figure makes it the goods weight."""
    from .ingest import GOODS
    low = after.lower().lstrip(" ,-:")
    return any(re.match(rf"{re.escape(g)}\b", low) for g in GOODS)


def size_tonnes(size: str) -> float | None:
    """How many tons a truck size carries: "25 ton" -> 25, "12 wheel" -> 25. None for feet (no ton figure)."""
    for v, dim in sizes_in(size or ""):
        t = _nominal(v, dim)
        if t is not None:
            return t
    return None


def fitting_sizes(company: str, weight: float) -> list[str]:
    """The company's truck sizes that can carry this weight of goods, smallest first (ton sizes only)."""
    ok = [o for o in size_options(company) if o.endswith(" ton") and (size_tonnes(o) or 0) >= weight - 0.01]
    return sorted(ok, key=lambda o: size_tonnes(o) or 0)


def _nominal(value: float, dim: str) -> float | None:
    """A size in tonnes, to compare a wheel count with a tonne figure. Feet cannot be turned into tonnes."""
    return value if dim == "tonnes" else WHEEL_TONNES.get(int(value)) if dim == "wheels" and float(value).is_integer() else None


def truck_ask_key(company: str) -> str:
    """The line that asks the owner if he has the truck: the company's own, or the usual one from the load."""
    return rules(company).get("truck_sizes", {}).get("ask", "q_have_truck")


def truck_verdict(company: str, text: str, decision: str | None = None, asked: bool = False,
                  requested: str = "", weight: float = 0) -> str | None:
    """What the owner said about his truck: "fits", "nofit", or None (nothing clear: ask).
    A size or type he names is checked against the company's. A plain yes / no counts only once the question was asked."""
    r = rules(company).get("truck_sizes", {})
    low = (text or "").lower()
    if any(w in low for w in ("पता नहीं", "नहीं पता", "pata nahi", "nahi pata", "maloom nahi", "मालूम नहीं")):
        return None                                          # "I don't know" is not a no
    if r.get("types") and any(w in low for w in _CLOSED) and not any(w in low for w in _OPEN):
        return "nofit"                                       # a container / trailer for an open-body company
    checked = [f for v, dim in sizes_in(text) if (f := _fits(r, v, dim)) is not None] if r else []
    if checked and all(checked) and requested:              # the load asks for one size: the owner must have that one
        want = {dim: v for v, dim in sizes_in(requested)}
        nominal = {_nominal(v, dim) for v, dim in sizes_in(requested)} - {None}
        for v, dim in sizes_in(text):
            if dim in want and abs(v - want[dim]) > 0.01:
                return "nofit"
            if dim not in want and nominal and _nominal(v, dim) is not None and _nominal(v, dim) not in nominal:
                return "nofit"                              # "10 wheel" (18 ton) for a 25 ton load
    if checked:
        if not all(checked):
            return "nofit"
    elif sizes_in(text) and weight:                          # no rule for what he said: it must carry the material
        nominal = [_nominal(v, dim) for v, dim in sizes_in(text) if _nominal(v, dim) is not None]
        if nominal:
            return "fits" if all(n + 0.01 >= weight for n in nominal) else "nofit"
    if checked:
        nominal = [_nominal(v, dim) for v, dim in sizes_in(text) if _nominal(v, dim) is not None]
        if weight and nominal and any(n + 0.01 < weight for n in nominal):
            return "nofit"                                   # a 9 ton truck for 25 tons of material
        return "fits"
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


def big_truck_note(load, phone: str, n: int) -> str:
    """What the load provider's chat is told when a flagged truck comes up (the field executive team is updated)."""
    return (f"A {n} ton truck came up for your {load.origin.title()} → {load.destination.title()} load. "
            f"Truck owner phone: {phone}. The field executive team is updated.")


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


def default_size(company: str) -> str:
    """The company's usual truck size ("25 ton"), or "" if none is set or it is not one the company takes."""
    d = rules(company).get("default_size", "")
    return d if d and size_ok(company, d) else ""


def form_defaults(company: str) -> dict:
    """What the load form starts with for this company: goods, truck type and the usual truck ton (only what is set)."""
    r = rules(company)
    out = {k: r[k] for k in ("goods", "truck_type") if r.get(k)}
    d = default_size(company)
    if d.endswith(" ton"):
        out["truck_ton"] = d
    return out


def second_call_groups(company: str) -> list[str]:
    """What the agent reads on the second (booking) call, in parts: the company's terms in Hindi. [] = none recorded."""
    return [g["hi"] for g in rules(company).get("second_call", {}).get("groups", [])]


def second_call_asks(company: str) -> list[str]:
    """For each part of the terms: what is said only if the owner asks about the amount in that part ("" = none)."""
    return [g.get("ask_hi", "") for g in rules(company).get("second_call", {}).get("groups", [])]


def second_call_payment(company: str) -> str:
    """What is said on the second call only if the owner asks how the payment is made ("" = nothing recorded)."""
    return rules(company).get("second_call", {}).get("pay_hi", "")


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
        out[-2:-1] = [out[-2] + " It starts by saying how many terms and precautions there are and asking if the owner wants to "
                      "listen before booking; if not, it goes straight to the final yes. The amounts are read with the terms; "
                      "an owner who asks the rate his booking was confirmed at is told it; any other question: call our agent again."]
        for n, g in enumerate(sc["groups"], 1):
            out += [f"{n}. " + " ".join(g["en"]) + (f" _If asked: {g['ask_en']}_" if g.get("ask_en") else "")]
        if sc.get("pay_hi"):
            out += ["", "If the owner asks how the payment is made (first or second call): 80% advance; 20% 10-15 days after the "
                    "booking company receives the POD and the damage report (longer if one is missing)."]
        if sc.get("brief"):
            out += ["", "### The second-call brief as received (2026-12-28)", "", "```", *sc["brief"], "```"]
        if sc.get("to_confirm"):
            out += ["", "### Second call: to confirm", ""] + [f"- {x}" for x in sc["to_confirm"]]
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
