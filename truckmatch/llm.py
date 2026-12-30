"""Language layer.

The LLM is used for two jobs only:
  * understand  - turn a free message ("kal Bhiwandi se Delhi 18 ton hai, rate?")
                  into structured fields;
  * speak       - phrase the engine's decision politely in the user's language.

Price decisions are never left to the LLM; they come from the pricing model and
the negotiation policy. This keeps the system auditable and hard to talk into
a bad deal.

TRUCKMATCH_LLM picks the model:
  * ollama  - a local model served by Ollama (OLLAMA_URL, OLLAMA_MODEL). It only
              reads replies; messages are sent as the templates, never reworded;
  * claude  - Claude (needs ANTHROPIC_API_KEY and the `anthropic` package);
  * off     - rule-based parsing and templates only.
If it is not set, Claude is used when a key is present, otherwise rules only, so
everything runs offline for testing. If the model fails, rules and templates are used.
"""
from __future__ import annotations

import json
import logging
import os
import re

import httpx

from .hindi import CURRENCY, amounts, ask_amount, normalize, tokens

log = logging.getLogger(__name__)

HINGLISH = ["hai", "nahi", "kya", "kal", "gaadi", "gadi", "chahiye", "bhai", "haan", "ji", "rate kya",
            "kitna", "chalega", "theek", "thik", "khali", "maal", "bolo", "sahab", "hazar", "bhejo"]


def detect_language(text: str) -> str:
    if re.search(r"[ऀ-ॿ]", text):
        return "hi"
    low = text.lower()
    return "hinglish" if sum(w in re.findall(r"[a-z]+", low) or w in low for w in HINGLISH) >= 1 else "en"


def parse_amount(text: str) -> float | None:
    """The amount being asked for: '85k', '48,000', 'adtalis hazaar', 'साढ़े अड़तालीस हज़ार', 'dedh lakh'."""
    return ask_amount(text)[0]


# Word lists are matched on normalized text (see hindi.normalize: no nukta, ँ -> ं).
YES = ["ok", "okay", "okk", "yes", "haan", "han", "ha", "haanji", "ji haan", "done", "chalega", "chalegi",
       "theek", "thik", "confirm", "agreed", "deal", "accept", "pakka", "sure", "fine", "sahi hai",
       "book kar do", "book karo", "👍",
       "हां", "हा", "हांजी", "जी हां", "ठीक", "चलेगा", "चलेगी", "ओके", "ओक", "पक्का", "डन", "कन्फर्म", "कंफर्म", "कनफर्म", "कन्फरम",
       "बुक कर दो", "बुक करो", "सही है", "यस"]
NO = ["no", "nahi", "nahin", "nai", "na", "mat", "nako", "rehne do", "rahne do", "busy", "cancel", "reject",
      "not", "not available", "nope", "dusri gaadi", "doosri gaadi", "dusri gadi", "dusra load", "doosra load",
      "नहीं", "नही", "ना", "मत", "रहने दो", "बिजी", "कैंसल", "दूसरी गाडी", "दूसरा लोड"]
# A clear walk-away (truck busy, not available, other load): close at once. A plain "nahi" is not one:
# the owner is often about to say "nahi, itne mein nahi hoga", so the agent asks for his rate instead.
WALKAWAY = ["busy", "cancel", "not available", "khali nahi", "khaali nahi", "dusri gaadi", "doosri gaadi",
            "dusri gadi", "dusra load", "doosra load", "nahi jana", "nahi jaana", "nahi jaunga", "rehne do",
            "rahne do", "mat karo", "mat bhejo", "interest nahi", "nako",
            "बिजी", "कैंसल", "खाली नहीं", "दूसरी गाडी", "दूसरा लोड", "नहीं जाना", "नहीं जाऊंगा", "रहने दो", "मत करो"]


def is_walkaway(text: str) -> bool:
    return _has(normalize(text).strip(), WALKAWAY)


# Asking for more without naming a figure.
MORE = ["kam hai", "badhao", "badha do", "badhaiye", "thoda aur", "aur do", "itne mein nahi", "itne me nahi",
        "itne main nahi", "zyada karo", "jyada karo", "rate kam", "kam pad",
        "कम है", "बढाओ", "बढा दो", "थोडा और", "और दो", "इतने में नहीं", "ज्यादा करो"]
# "The price is too low" in the many ways owners say it, with no figure: checked before WAIT, because some contain a
# question word ("इतने में कौन जाएगा") or "देखते" ("बढ़ाओ तो देखते हैं"). Never "इतने में" alone: "इतने में चलेगा" is a yes.
LOW_PRICE = ["kaun jayega", "kaun jaega", "kaun jaayega", "kam lag", "kam lagta", "nahi padta", "nahi padega",
             "nahi pad raha", "nahi jamega", "nahi jam raha", "parvadta nahi", "nuksan", "nuksaan", "ghata", "ghaata",
             "bahut kam", "itna kam", "itne kam", "thoda badha", "kuch badha", "badha dijiye", "badha do", "aur kar do",
             "aur karo", "diesel nahi niklega", "kharcha nahi niklega", "rate badha", "rate theek nahi", "rate sahi nahi",
             "kam rate", "kam bhada", "bhada kam", "kiraya kam", "itne me nahi", "itne mein nahi", "itne main nahi",
             "itne me to nahi", "itne mein to nahi", "itne me kaise", "itne mein kaise", "nahi chalega itne",
             "कौन जाएगा", "कौन जायेगा", "कम लग", "कम लगता", "नहीं पडता", "नहीं पडेगा", "नहीं पड रहा", "नहीं जमेगा",
             "नहीं जम रहा", "परवडता नहीं", "नुकसान", "घाटा", "बहुत कम", "इतना कम", "इतने कम", "थोडा बढा", "कुछ बढा",
             "बढा दीजिए", "बढा दीजिये", "बढा दो", "और कर दो", "और करो", "डीजल नहीं निकलेगा", "खर्चा नहीं निकलेगा",
             "रेट बढा", "रेट ठीक नहीं", "रेट सही नहीं", "कम रेट", "कम भाडा", "भाडा कम", "किराया कम", "इतने में नहीं",
             "इतने में तो नहीं", "इतने में कैसे", "नहीं चलेगा इतने"]
# Postponing, asking a question or just picking up the call: never a yes.
WAIT = ["baad mein", "baad me", "baadme", "sochke", "soch ke", "soch kar", "batata", "bataunga", "dekhta",
        "dekhte", "call karo", "call karna", "phone karo", "kaun", "kahan", "kidhar", "kab", "hello", "bolo",
        "boliye", "hmm", "ruko", "ek minute", "ek second", "second", "bataiye", "bataie",
        "batao", "sun", "sunao", "suniye", "namaste", "namaskar", "sochta", "sochti", "sochenge", "sochna",
        "think", "later", "call you", "call back", "will tell", "let me", "wait",
        "बाद में", "सोच", "बताता", "बताऊंगा", "देखता", "कॉल करो", "कॉल करना", "कौन", "कहां", "कब", "हेलो",
        "हैलो", "बोलो", "बोलिए", "बोलिये", "हम्म", "रुको", "बताइए", "बताइये", "बताओ", "सुन", "सुनिए", "सुनो",
        "सेकंड", "नमस्ते", "नमस्कार", "सोचता", "सोचेंगे", "सोचना",
        # "हाँ जी मालूम है" = "yes, I know", not a yes to the price (call 20261219, 14:31)
        "maloom", "malum", "pata hai", "मालूम", "पता है",
        # "पता नहीं" = "I don't know": never a no to the price (people near the owner say it all the time)
        "pata nahi", "pata nahin", "nahi pata", "पता नहीं", "नहीं पता"]
# With an amount, these mean the owner is naming his own price, not accepting ours.
ASKING = ["chahiye", "do", "dedo", "de do", "lagega", "final", "minimum", "kam se kam", "kar do", "karo",
          "se kam nahi", "se neeche nahi", "चाहिए", "दो", "दे दो", "लगेगा", "फाइनल", "कम से कम", "कर दो", "करो"]

# An amount said with these is a difference ("2000 aur"), not a total price.
RELATIVE = ["aur", "badha", "badhao", "badha do", "upar", "extra", "plus", "zyada", "jyada", "more",
            "और", "बढा", "बढाओ", "ऊपर", "एक्स्ट्रा", "ज्यादा"]

# A range or a choice between two figures ("40 se 45 ke beech", "50 ya 45"): not one ask (finding U7).
CHOICE = ["ya", "or", "beech", "between", "tak", "या", "बीच", "तक"]
# A question is never a yes: "chalega kya?" (finding U4).
QUESTION = ["kya", "kyaa", "क्या"]
LAUGH = {"ha", "haha", "hahaha", "हा", "हाहा"}
_REL = {normalize(w) for w in RELATIVE if " " not in w}

_B = r"[a-z0-9\u0900-\u097f]"


def _has(low: str, words: list[str]) -> bool:
    return any(re.search(rf"(?<!{_B}){re.escape(normalize(w))}(?!{_B})", low) for w in words)


def _relative(toks: list[str], a: dict) -> bool:
    """'do hazaar aur badha do' / '5000 extra': the figure is a difference, not a total."""
    near = toks[max(a["start"] - 1, 0):a["start"]] + toks[a["end"]:a["end"] + 1]
    return any(t in _REL for t in near)


# Owner questions on a phone call (didn't hear, wait, route, tonnes, ...): see owner_queries.py.


def classify_reply(text: str) -> tuple[str, float | None]:
    """Returns ('accept'|'counter'|'reject'|'unclear', amount). Works on typed text and on
    speech-to-text output in Roman or Devanagari Hindi. When unsure it says 'unclear', never 'accept'."""
    low = normalize(text).strip()
    low = re.sub(r"(?<![a-z0-9\u0900-\u097f])(hai|है|ho|हो)\s+(na|ना)\s*[?.!]*$", r"\1", low)  # "theek hai na"
    toks = tokens(text)
    found = amounts(text)
    if any(a["context"] for a in found):               # advance / toll / diesel figures: let a human or LLM read it
        return "unclear", None
    kept = [a for a in found if not a["negated"]]
    after_first = [t for t in toks[kept[0]["end"]:kept[0]["end"] + 2] if t not in CURRENCY] if kept else []
    if len({a["value"] for a in kept}) >= 2 and (_has(low, CHOICE) or after_first[:1] in (["se"], ["से"])):
        return "unclear", None                          # "40 se 45 ke beech", "50 ya 45"
    question = "?" in text or _has(low, QUESTION)
    if kept:
        a = kept[-1]
        if _relative(toks, a):                          # "do hazaar aur badha do" = +2000, not an ask of 2000
            return "counter", None
        if question:                                    # "50 mein chalega kya?" proposes 50
            return "counter", a["value"]
        if _has(low, YES) and not _has(low, ASKING):
            return "accept", a["value"]
        return "counter", a["value"]
    if found:                                           # "45 mein nahi hoga": refuses our figure, wants more
        return "counter", None
    if toks and all(t in LAUGH for t in toks) and len(toks) >= 2:
        return "unclear", None                          # "ha ha ha" is laughter, not "haan"
    if _has(low, LOW_PRICE):                            # "ये कम है", "इतने में कौन जाएगा": wants more, no figure
        return "counter", None
    if _has(low, WAIT):
        return "unclear", None
    if _has(low, MORE):
        return "counter", None
    if _has(low, NO):
        return "reject", None
    if question:
        return "unclear", None
    if _has(low, YES):
        return "accept", None
    return "unclear", None


# ------------------------------------------------------------------ templates
T = {
    "en": {
        "carrier_offer": "Namaste {name}. A load is available near your truck {vehicle}: {origin} → {dest}{by}, "
                         "{weight} t {material}, pickup {date}. Freight offered: ₹{price:,.0f} "
                         "(payment {terms}). No commission is taken from you. Shall I book it?",
        "carrier_counter": "Thank you. The best I can offer for this trip is ₹{price:,.0f}. "
                           "This is close to today's market rate for this lane. Shall I confirm?",
        "carrier_final": "₹{price:,.0f} is the final figure the shipper has approved. Reply OK to lock it.",
        "carrier_readback": "To confirm: ₹{price:,.0f} for this trip, final? Please reply yes or no.",
        "carrier_confirmed": "Booked ✅ {origin} → {dest} at ₹{price:,.0f}. Report for loading on {date} at "
                             "{shipper}. Contact: {phone}. Please share the driver's number.",
        "carrier_closed": "Understood, thank you. I will send you the next load on your route.",
        "carrier_ask_rate": "Understood. Then please tell me your price or rate for this trip.",
        "carrier_lost": "Sorry, this load has just been booked. I will message you for the next one on your route.",
        "shipper_ask": "To find a truck, please share: {missing}.",
        "shipper_quote": "For {origin} → {dest}, {weight} t, {ttype}, pickup {date}: today's market range is "
                         "₹{low:,.0f}–₹{high:,.0f}. Expected booking around ₹{fair:,.0f}, plus a flat platform "
                         "fee of {fee_pct}% shown openly. {n} suitable truck(s) nearby. Shall I start booking "
                         "within ₹{ceiling:,.0f}?",
        "shipper_booked": "Truck booked ✅ {vehicle} ({owner}, rated {rating}/5) for {origin} → {dest} at "
                          "₹{price:,.0f} + fee ₹{fee:,.0f}. Driver contact will follow.",
        "shipper_need_more": "No truck accepted within ₹{ceiling:,.0f}. The lowest ask received is ₹{ask:,.0f}. "
                             "Shall I book at ₹{ask:,.0f}, or wait for more trucks?",
        "shipper_no_trucks": "No suitable truck is nearby right now. Your load is kept active and owners heading "
                             "this way will be contacted as they become free.",
        "feedback_thanks": "Thank you for your feedback! You rated {name} {score}/5. "
                           "This helps us match better trucks and loads.",
        "feedback_noted": "Thank you for sharing your experience. We have noted your feedback.",
    },
    "hinglish": {
        "carrier_offer": "Namaste {name} ji. Aapki gaadi {vehicle} ke paas load hai: {origin} → {dest}{by}, "
                         "{weight} ton {material}, loading {date}. Bhada: ₹{price:,.0f} (payment {terms}). "
                         "Aapse koi commission nahi liya jayega. Book karein?",
        "carrier_counter": "Dhanyavaad. Is trip ke liye ₹{price:,.0f} de sakte hain. Aaj ke market rate ke "
                           "aas-paas hai. Confirm karein?",
        "carrier_final": "₹{price:,.0f} final hai, party ne approve kiya hai. Lock karne ke liye OK bhejiye.",
        "carrier_readback": "Ek baar confirm kar dijiye: ₹{price:,.0f} pakka? Haan ya nahi boliye.",
        "carrier_confirmed": "Booking pakki ✅ {origin} → {dest}, ₹{price:,.0f}. Loading {date} ko {shipper} "
                             "par. Contact: {phone}. Driver ka number bhej dijiye.",
        "carrier_closed": "Theek hai, dhanyavaad. Aapke route ka agla load aate hi bhejenge.",
        "carrier_ask_rate": "Theek hai. Aap phir apna price ya rate bata dijiye, kitne mein chalega?",
        "carrier_lost": "Maaf kijiye, ye load abhi book ho gaya. Agla load aapke route par bhejenge.",
        "shipper_ask": "Gaadi dhundhne ke liye ye bata dijiye: {missing}.",
        "shipper_quote": "{origin} → {dest}, {weight} ton, {ttype}, loading {date}: aaj ka market ₹{low:,.0f}–"
                         "₹{high:,.0f} hai. Lagbhag ₹{fair:,.0f} mein booking hogi, upar se {fee_pct}% fixed "
                         "platform fee (khula). Paas mein {n} gaadiyan hain. ₹{ceiling:,.0f} tak booking "
                         "shuru karein?",
        "shipper_booked": "Gaadi book ✅ {vehicle} ({owner}, rating {rating}/5), {origin} → {dest}, "
                          "₹{price:,.0f} + fee ₹{fee:,.0f}. Driver ka number jaldi bhejenge.",
        "shipper_need_more": "₹{ceiling:,.0f} tak koi gaadi nahi mili. Sabse kam maang ₹{ask:,.0f} hai. "
                             "₹{ask:,.0f} par book karein ya aur gaadiyon ka intezaar karein?",
        "shipper_no_trucks": "Abhi paas mein sahi gaadi nahi hai. Load active rakha gaya hai, is taraf aane "
                             "wali gaadiyon se baat ki jayegi.",
        "feedback_thanks": "Aapke feedback ke liye dhanyavaad! Aapne {name} ko {score}/5 rating di. "
                           "Isse hum behtar matching kar payenge.",
        "feedback_noted": "Aapka experience share karne ke liye shukriya. Humne note kar liya hai.",
    },
}
T["hi"] = T["hinglish"]   # Devanagari templates can be added; Hinglish is the WhatsApp norm

# Phone calls: spoken Hindi in Devanagari for the voice (Indic Parler / indic-tiny). Prices, numbers, cities and
# dates are turned into words by hindi.spoken_facts, so "₹48,500" is said "अड़तालीस हज़ार पाँच सौ रुपये".
# Short sentences: a phone line is harder to follow than a chat. Further details: our agent calls the owner back.
T["voice"] = dict(T["hinglish"], **{
    "carrier_offer": "नमस्ते जी, मैं तेज़ सेतु से बोल रही हूँ। {by}{origin} से {dest} का लोड है, {weight} टन, "
                     "{date} को लोडिंग। भाड़ा {price}। कन्फ़र्म कीजिए।",
    "carrier_counter": "इस ट्रिप के लिए हम {price} दे सकते हैं। ये आज के मार्केट रेट के आस-पास है। कन्फ़र्म कीजिए।",
    "carrier_final": "{price} फ़ाइनल है, पार्टी ने अप्रूव किया है। पक्का करें?",
    # A yes without the price ("हाँ") may be someone near the owner: the price is said back once before it counts.
    "carrier_readback": "अच्छा, फिर {price} में पक्का?",
    # The first-call yes is noted, not booked: our agent confirms and the second call (the terms) books it.
    "carrier_confirmed": "ठीक है सर, आपकी हाँ नोट कर ली है। {origin} से {dest}, {price}, {date} को लोडिंग। "
                         "हमारा एजेंट आपको कॉल करके कन्फ़र्म करेगा। धन्यवाद।",
    "carrier_closed": "ठीक है सर, हम आपको फिर कभी कॉल करेंगे। धन्यवाद।",
    # The price is fixed on calls: said when the owner asks for more (first time, then one last time).
    "carrier_fixed": "इस रूट का रेट {price} फ़िक्स है, इससे ज़्यादा नहीं हो पाएगा। कन्फ़र्म कीजिए।",
    "carrier_fixed_last": "जी, {price} ही फ़ाइनल रेट है। हाँ या नहीं बोलिए।",
    "carrier_ask_rate": "ठीक है। आप फिर अपना प्राइस या रेट बता दीजिए और कन्फ़र्म कीजिए।",
    # The user gave a route rate: the call starts 5% below it. Not agreeing -> his price is asked; above the rate ->
    # "up to the rate, not more"; still more or no -> the call closes politely.
    "carrier_what_price": "ठीक है सर। आप कितने में करेंगे? अपना रेट बता दीजिए।",
    "carrier_upto": "हम ज़्यादा से ज़्यादा {price} तक दे सकते हैं, इससे ऊपर नहीं। कन्फ़र्म कीजिए।",
    "carrier_lost": "माफ़ कीजिए, ये लोड अभी बुक हो गया। अगला लोड आपके रूट पर बताएंगे।",
    # Call-only lines (said by the voice agent itself, not by the Coordinator)
    "voice_didnt_catch": "माफ़ कीजिए, ठीक से सुनाई नहीं दिया। एक बार फिर बोलिए?",
    "quiet_repeat": "माफ़ कीजिए, आपकी आवाज़ साफ़ नहीं आई। ज़रा फ़ोन के पास आकर फिर से बोलिए।",
    "voice_repeat_short": "जी, हमारे पास {origin} से {dest} का लोड है। भाड़ा {price}। {open_q}",
    "voice_go_on": "जी, बोलिए।",
    # The question that is open right now: every answer below ends with it (docs/owner-query-findings.md).
    "open_offer": "कन्फ़र्म कीजिए।",
    "open_final": "पक्का करें?",
    "open_yes_no": "हाँ या नहीं बोलिए।",
    "open_rate": "आपका रेट क्या है?",
    "open_readback": "{price} में कन्फ़र्म कीजिए। हाँ या नहीं बोलिए।",
    # Owner's questions about the load: one short fact from the load record, then the open question.
    "q_route": "{origin} से माल उठाना है और {dest} पहुँचाना है। {weight} टन माल है, {truck} गाड़ी चाहिए, {date} को लोडिंग। {open_q}",
    # Weight also names the truck: the ears often catch only "कितने टन" of "कितने टन का ट्रक चाहिए".
    "q_weight": "{weight} टन माल है, {truck} गाड़ी चाहिए। {open_q}",
    "q_truck_size": "{weight} टन माल है, तो {weight} टन या उससे बड़ी {truck} गाड़ी चाहिए। {open_q}",
    "q_truck": "{truck} गाड़ी चाहिए। {open_q}",
    "q_material": "{material} का माल है, {weight} टन। {open_q}",
    "q_company": "कंपनी का नाम हमारा एजेंट कॉल करके बताएगा। माल {material} का है, {weight} टन। {open_q}",
    "q_company_unknown": "कंपनी का नाम हमारा एजेंट कॉल करके बताएगा। {weight} टन माल है, माल क्या है ये भी वही बताएगा। {open_q}",
    "q_material_unknown": "{weight} टन माल है। माल क्या है, ये हमारा एजेंट कॉल करके बताएगा। {open_q}",
    "q_load": "{material} का लोड है, {weight} टन। {origin} से {dest} ले जाना है। {open_q}",
    "q_load_unknown": "{weight} टन का लोड है, {origin} से {dest} ले जाना है। "
                      "माल क्या है, ये हमारा एजेंट कॉल करके बताएगा। {open_q}",
    "q_date": "{date} को लोडिंग है। {open_q}",
    "q_rate": "भाड़ा {price} है। {open_q}",
    "q_payment_advance": "अस्सी परसेंट एडवांस, बाकी माल पहुँचने पर। {open_q}",
    "q_payment_days": "पेमेंट {days} दिन में मिलेगा। {open_q}",
    "q_more": "जी। {truck} गाड़ी चाहिए, {weight} टन माल है। {date} को लोडिंग। भाड़ा {price}। {open_q}",
    "pay_berger": "पेमेंट अस्सी प्रतिशत लोडिंग के बाद, लोडिंग स्लिप जमा करने पर, और बीस प्रतिशत पीओडी मिलने के बाद होगा।",
    "q_payment_berger": "पेमेंट अस्सी प्रतिशत लोडिंग के बाद, लोडिंग स्लिप जमा करने पर, और बीस प्रतिशत पीओडी मिलने के बाद होगा। {open_q}",
    # Company charges: the fact is told, never the amount. First call: our agent calls and tells it.
    "q_labour": "लोडिंग और अनलोडिंग दोनों का पैसा रोलिंग रेडियस देगा। कितना मिलेगा, ये हमारा एजेंट कॉल करके बताएगा। {open_q}",
    # Raydean (docs/companies/raydean.md): only what the brief says plainly
    "q_truck_radian": "ओपन डाला गाड़ी चाहिए, हाफ या फुल बॉडी, सत्रह से चालीस फ़ुट की। {open_q}",
    "q_munshiyana": "मुंशियाना नहीं लगेगा। {open_q}",
    # the first call: does the owner have the truck wanted? (companies.truck_verdict reads the answer)
    # the truck question is open: he says how many tons / wheels / feet his truck is (a plain yes also counts)
    "q_have_truck_size": "पहले बताइए, हमें {size} की {truck} गाड़ी चाहिए। आपकी गाड़ी {ask} की है?",
    "q_have_truck": "पहले बताइए, हमें {weight} टन माल के लिए {truck} गाड़ी चाहिए। आपकी गाड़ी कितने टन की और कितने चक्के की है?",
    "truck_ok_tell": "ठीक है। माल {material} का है, वज़न {weight} टन है।",
    "truck_ok_tell_unknown": "ठीक है। माल का वज़न {weight} टन है।",
    "q_truck_req": "{size} की {truck} गाड़ी चाहिए, माल {weight} टन है। {open_q}",
    "q_have_truck_berger": "पहले बताइए, हमें नौ टन यानी छह चक्के की, अठारह टन यानी दस चक्के की, पच्चीस टन यानी बारह चक्के की, तीस टन, या चौदह चक्के की ओपन बॉडी गाड़ी चाहिए। आपकी गाड़ी कितने टन की और कितने चक्के की है?",
    "q_have_truck_bajrang": "पहले बताइए, हमें दस से चालीस टन की ओपन बॉडी गाड़ी चाहिए। आपकी गाड़ी कितने टन की और कितने चक्के की है?",
    "q_have_truck_raydean": "पहले बताइए, हमें सत्रह से चालीस फ़ुट की ओपन डाला गाड़ी चाहिए, हाफ या फुल बॉडी। आपकी गाड़ी कितने फ़ुट की है?",
    "truck_no_fit": "ठीक है जी, ये लोड आपकी गाड़ी के लिए नहीं है। ज़रूरत हुई तो हमारा एजेंट आपको कॉल करेगा। धन्यवाद।",
    # second call: the booking call (typed "book <number>"): the terms are read, then a final yes
    "book_open": "नमस्ते जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो रही है। उससे पहले कुछ शर्तें बतानी हैं। ध्यान से सुन लीजिए।",
    "book_open_plain": "नमस्ते जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो रही है।",
    "book_open_listen": "नमस्ते जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो रही है। इसके लिए {n} शर्तें और सावधानियाँ हैं। क्या आप बुकिंग से पहले इन्हें सुनना चाहेंगे? हाँ या नहीं बोलिए।",
    "book_open_listen_one": "नमस्ते जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो रही है। इसके लिए एक शर्त है। क्या आप बुकिंग से पहले इसे सुनना चाहेंगे? हाँ या नहीं बोलिए।",
    "book_listen_q": "क्या आप बुकिंग से पहले ये शर्तें और सावधानियाँ सुनना चाहेंगे? हाँ या नहीं बोलिए।",
    "book_listen_again": "माफ़ कीजिए, साफ़ सुनाई नहीं दिया। क्या आप बुकिंग से पहले शर्तें सुनना चाहेंगे? हाँ या नहीं बोलिए।",
    "book_skip": "ठीक है जी। बुकिंग पक्की कर दें? हाँ या नहीं बोलिए।",
    "book_ok": "ठीक है?",
    "book_final": "क्या आप ये सभी शर्तें मानते हैं? बुकिंग पक्की कर दें? हाँ या नहीं बोलिए।",
    "book_final_plain": "बुकिंग पक्की कर दें? हाँ या नहीं बोलिए।",
    "book_done": "धन्यवाद जी, आपकी बुकिंग पक्की हो गई। आगे की जानकारी हमारा एजेंट देगा।",
    "book_declined": "ठीक है जी, हमारा एजेंट आपसे बात करेगा। धन्यवाद।",
    # Second call: the owner has talked to our agent and has his number, so he is asked to call him again.
    "book_tell": "ये जानकारी के लिए हमारे एजेंट को दोबारा कॉल कर लीजिए। हाँ या नहीं बोलिए।",
    "book_rate_agent": "रेट और रकम जानने के लिए हमारे एजेंट को दोबारा कॉल कर लीजिए। ठीक है?",
    "q_load_days_radian": "लोडिंग-अनलोडिंग में दो से चार दिन लग सकते हैं। {open_q}",
    # Bajrang Wire (docs/companies/bajrang-wire.md)
    "q_truck_bajrang": "ओपन बॉडी गाड़ी चाहिए, दस से चालीस टन की। {open_q}",
    "q_load_days_bajrang": "लोडिंग में एक से दो दिन और अनलोडिंग में भी एक से दो दिन लगते हैं। {open_q}",
    "q_halting_bajrang": "{hours} घंटे के बाद हॉल्टिंग मिलेगा। कितना मिलेगा, ये हमारा एजेंट कॉल करके बताएगा। {open_q}",
    "q_halting": "लोडिंग-अनलोडिंग में दो से चार दिन लग सकते हैं। गाड़ी प्लांट पहुँचने के बाद पहले {hours} घंटे का कोई हॉल्टिंग नहीं है, उसके बाद हॉल्टिंग मिलेगा। कितना मिलेगा, ये हमारा एजेंट कॉल करके बताएगा। {open_q}",
    "q_loading_radian": "लोडिंग-अनलोडिंग का कोई चार्ज हमारी तरफ़ से नहीं दिया जाएगा, सब कुछ प्लांट ख़ुद करता है। {open_q}",
    "q_safety_radian": "सेफ़्टी शूज़ या किसी सेफ़्टी गियर की ज़रूरत नहीं है। {open_q}",
    "q_who": "जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest} का लोड है, "
             "भाड़ा {price}। {open_q}",
    "q_purpose": "जी, हम ट्रक के लिए लोड देते हैं। {by}{origin} से {dest} का लोड है, भाड़ा {price}। {open_q}",
    "q_machine": "जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest} का लोड है, भाड़ा {price}। {open_q}",
    # Not in the load record, or needs the business's own answer (commission, where the number came from...).
    "q_agent_will_tell": "ये जानकारी हमारा एजेंट कॉल करके बताएगा। {open_q}",
    # These end the call politely.
    "end_not_free": "ठीक है सर, हम आपको फिर कभी कॉल करेंगे। धन्यवाद।",
    "end_busy": "ठीक है सर, हम बाद में कॉल करेंगे। धन्यवाद।",
    "end_wrong_number": "माफ़ कीजिए जी, गलत नंबर लग गया। धन्यवाद।",
    "end_dont_call": "ठीक है सर, अब कॉल नहीं करेंगे। धन्यवाद।",
    "end_human": "ठीक है सर, हमारा एजेंट आपको कॉल करेगा। धन्यवाद।",
    # Fallback steps when the reply was not understood (no apology, a narrower question each time).
    "nu_choice": "{price} में कन्फ़र्म कीजिए। हाँ या नहीं बोलिए।",
    "nu_give_up": "ठीक है सर, हमारा एजेंट आपको कॉल करके पूरी बात बताएगा। धन्यवाद।",
    "repeat_give_up": "लगता है आवाज़ साफ़ नहीं आ रही। मैं थोड़ी देर में फिर कॉल करती हूँ। धन्यवाद।",
    "voice_are_you_there": "हैलो, क्या आप मुझे सुन पा रहे हैं?",
    "voice_bye_silent": "लगता है आवाज़ नहीं आ रही। मैं बाद में फिर कॉल करती हूँ। धन्यवाद।",
    "voice_callback": "ठीक है, मैं पार्टी से बात करके आपको वापस बताती हूँ। धन्यवाद।",
})

# The agent speaks of itself in the first person, and Hindi verbs show the speaker's gender: a female voice says
# "बोल रही हूँ", a male voice "बोल रहा हूँ". The lines above are written female; set_agent_gender("male") rewrites
# only those first-person endings ("आवाज़ नहीं आ रही" is about the line, not the speaker, and stays).
_VOICE_FEMALE = dict(T["voice"])
_MASCULINE = (("रही हूँ", "रहा हूँ"), ("ती हूँ", "ता हूँ"), ("ूँगी", "ूँगा"))


def set_agent_gender(gender: str):
    """'female' or 'male': must match the voice the mouth uses (voice/call_settings.py AGENT_VOICE)."""
    for k, v in _VOICE_FEMALE.items():
        if isinstance(v, str) and gender == "male":
            for f, m in _MASCULINE:
                v = v.replace(f, m)
        T["voice"][k] = v


_REPLY_GUIDE = """A truck owner in India replied to a freight price offer (Hindi, Hinglish or English).
decision is one of:
  accept  - clearly agrees to the offered price
  counter - asks for a different price, with or without a figure
  reject  - will not take the load (truck busy, not available, not interested)
  unclear - asks a question, postpones, or you are not sure
amount_inr is the price the owner asks for, in rupees ("58" or "58 hazar" = 58000), else null.
Examples:
  "haan chalega" -> {"decision": "accept", "amount_inr": null}
  "58 lagega bhai" -> {"decision": "counter", "amount_inr": 58000}
  "मेरी गाड़ी फ्री नहीं है" -> {"decision": "reject", "amount_inr": null}
  "kal phone karta hoon" -> {"decision": "unclear", "amount_inr": null}
"""


# Questions that have a fixed spoken answer. Nothing here ends a call or touches the price.
_QUESTIONS = {
    "route": "from where to where the load goes, pickup or drop place",
    "weight": "how heavy the load is",
    "truck": "which kind of truck or body is needed",
    "date": "when or what time the loading is",
    "rate": "how much money is offered for this trip",
    "payment": "how and when the money is paid, advance or balance",
    "material": "what goods are to be carried",
    "who": "who is calling, which company",
    "machine": "whether the caller is a real person or a computer",
    "commission": "whether any commission or cut is taken",
    "other_detail": "another practical detail: toll, diesel, unloading, detention, labour, documents",
}
CALL_TIMEOUT = 5.0             # longest a caller is kept waiting for the model


def company_by(lang: str, company: str) -> str:
    """The phrase that names the company the load is for, to drop into a template as {by}. Never on a call (voice):
    the company is not named there; an owner who asks is told our agent will tell him (q_company)."""
    company = " ".join(str(company or "").split())
    if not company:
        return ""
    return {"voice": "", "hinglish": f" ({company} ka)", "hi": f" ({company} ka)"}.get(lang, f" for {company}")


class LLM:
    def __init__(self, model: str = "claude-sonnet-5-5"):
        self.client = None
        self.model = model
        provider = os.environ.get("TRUCKMATCH_LLM", "").strip().lower()
        if provider not in ("", "ollama", "claude", "off"):
            raise ValueError(f"TRUCKMATCH_LLM must be ollama, claude or off, not {provider!r}")
        self.local = provider == "ollama"
        if self.local:
            self.model = os.environ.get("OLLAMA_MODEL", "qwen3.5:4b")
            self.url = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
        elif provider != "off" and os.environ.get("ANTHROPIC_API_KEY"):
            try:
                import anthropic
                self.client = anthropic.Anthropic()
            except ImportError:
                self.client = None

    @property
    def online(self):
        return self.local or self.client is not None

    def _ask(self, prompt: str, as_json: bool = False, timeout: float | None = None) -> str:
        """One prompt, one answer. Returns "" if the local model can't be reached."""
        if not self.local:
            r = self.client.messages.create(model=self.model, max_tokens=300,
                                            messages=[{"role": "user", "content": prompt}])
            return r.content[0].text
        body = {"model": self.model, "messages": [{"role": "user", "content": prompt}], "stream": False,
                "think": False, "keep_alive": "30m", "options": {"temperature": 0, "num_predict": 300}}
        if as_json:
            body["format"] = "json"
        try:
            r = httpx.post(f"{self.url}/api/chat", json=body, 
                           timeout=timeout or float(os.environ.get("OLLAMA_TIMEOUT", 20)))
            r.raise_for_status()
            return r.json()["message"]["content"]
        except (httpx.HTTPError, KeyError, ValueError) as e:
            log.warning("local LLM unavailable, using rules/templates: %s", e)
            return ""

    def match_question(self, text: str) -> str | None:
        """Which known question is the truck owner asking, in words the rules don't know? None if not sure."""
        if not self.online:
            return None
        options = "\n".join(f"  {k} - {v}" for k, v in _QUESTIONS.items())
        prompt = ("A truck owner in India said this on a phone call about a freight load (Hindi, may be badly "
                  f"transcribed). Which question are they asking?\n{options}\n  none - not one of these questions, "
                  "a statement, noise, or you are not sure\n"
                  f'Message: {text}\nAnswer as JSON: {{"question": "..."}}')
        try:
            out = self._ask(prompt, as_json=True, timeout=CALL_TIMEOUT)
            found = json.loads(re.search(r"\{.*\}", out, re.S).group(0)).get("question")
        except Exception as e:                       # a call must carry on whatever the model does
            log.warning("question matching failed: %s", e)
            return None
        return found if found in _QUESTIONS else None

    def chat_answer(self, question: str, data: str, history: list | None = None) -> str:
        """Answer a chat question from the user's own deal data (JSON text). "" if unsure or the model is off.
        Explains only: it has no price band and cannot change a deal. The caller checks every number in the reply."""
        if not self.online:
            return ""
        past = "".join(f"User: {q}\nYou: {a}\n" for q, a in (history or []))
        prompt = ("You are the chat assistant of TruckMatch, a freight booking service in India. Answer in the "
                  "language the user wrote (English, Hindi or Hinglish), in at most 2 short sentences.\n"
                  "STRICT RULES:\n"
                  "- Say only what the FACTS say, in the same meaning. Add nothing: no history, no guesses, no "
                  "advice, no promises, no 'we will contact trucks', no prices that are not in the FACTS.\n"
                  "- Never agree to a price, negotiate, or book anything.\n"
                  "- If the FACTS do not answer the question, reply exactly: UNKNOWN\n"
                  "- To post a load the user writes e.g. 'Need truck Mumbai to Delhi 12 ton paint container tomorrow'.\n\n"
                  "Example. FACTS: The user's load L-1: Pune to Chennai, 12 tonnes, container truck, pickup 23 Dec 2026. "
                  "Status: looking for a truck, none booked yet. Agreed price: none yet.\n"
                  "User: status kya hai?\nYou: Aapka Pune se Chennai ka 12 tonnes ka load abhi truck dhoondh raha hai, "
                  "abhi koi truck book nahi hua.\n\n"
                  f"FACTS:\n{data}\n\n{past}User: {question}\nYou:")
        out = self._ask(prompt, timeout=float(os.environ.get("CHAT_TIMEOUT", 15))).strip()
        out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
        out = " ".join(re.split(r"(?<=[.!?।])\s+", out)[:2])           # a small model rambles: keep two sentences
        return "" if not out or "UNKNOWN" in out.upper() else out

    def small_talk(self, text: str, history: list | None = None) -> str:
        """A short friendly reply to a message that is not a load, a truck or a question about a deal ("hi", "thanks").
        It promises nothing and quotes no prices. "" if the model is off or fails."""
        if not self.online:
            return ""
        past = "".join(f"User: {q}\nYou: {a}\n" for q, a in (history or []))
        prompt = ("You are the chat assistant of TruckMatch (Tez Setu), a truck booking service in India. The user's "
                  "message is not a load or truck posting. Reply in 1-2 short, friendly sentences, in the language the "
                  "user wrote (English, Hindi or Hinglish).\n"
                  "- If it is a greeting, greet back and say you can book a truck for their load, or find a load for "
                  "their empty truck. Show this example: 'Need truck Mumbai to Delhi 12 ton paint container tomorrow'.\n"
                  "- If it is thanks or goodbye, answer in a few words.\n"
                  "- If it is about something else, say politely that you only help with trucks and loads.\n"
                  "- Never state prices, rates, numbers, dates or promises, and never agree to or book anything.\n\n"
                  f"{past}User: {text}\nYou:")
        out = self._ask(prompt, timeout=float(os.environ.get("CHAT_TIMEOUT", 15))).strip()
        out = re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()
        return " ".join(re.split(r"(?<=[.!?।])\s+", out)[:2])

    def speak(self, key: str, lang: str, **facts) -> str:
        """Fill the template. If a model is available, let it polish the wording without changing facts."""
        facts["by"] = company_by(lang, facts.pop("company", ""))      # "" when the load has no company
        if lang == "voice":                                  # phone call: spoken Hindi, never rewritten by an LLM
            from .hindi import spoken_facts
            return T["voice"][key].format(**spoken_facts(facts))
        text = T.get(lang, T["en"])[key].format(**facts)
        if self.local or not self.online:    # a small local model adds things ("Hi [Name]"): send the template
            return text
        prompt = (f"Rewrite this WhatsApp message for an Indian {'truck owner' if key.startswith('carrier') else 'factory logistics manager'} "
                  f"in {'Hinglish (Roman script)' if lang == 'hinglish' else 'Hindi (Devanagari)' if lang == 'hi' else 'simple English'}. "
                  "Keep every number, name, date and place exactly as given. Polite, short, no new promises.\n\n" + text)
        return self._ask(prompt).strip() or text

    def understand(self, text: str, kind: str, timeout: float | None = None) -> dict:
        """Structured extraction from a free message. kind = 'load' | 'truck' | 'reply'.
        timeout: seconds to wait for a local model (phone calls can't wait the default 20)."""
        if not self.online:
            return {}
        schema = {
            "load": "origin, destination, weight_tonnes, truck_type, pickup_date (YYYY-MM-DD), material, budget_inr",
            "truck": "vehicle_no, truck_type, capacity_tonnes, current_city, available_date (YYYY-MM-DD), preferred_destinations (list)",
            "reply": "decision (accept|counter|reject|unclear), amount_inr",
        }[kind]
        prompt = f"Extract JSON with keys: {schema}. Use null when absent. Message:\n{text}\nJSON only."
        if kind == "reply":
            prompt = _REPLY_GUIDE + prompt
        try:
            out = json.loads(re.search(r"\{.*\}", self._ask(prompt, as_json=True, timeout=timeout), re.S).group(0))
        except Exception:
            return {}
        if kind != "reply":
            return out
        out = self._clean_reply(out)
        if self.local:                  # a small model invents figures: take the amount only from the owner's words
            out["amount_inr"] = parse_amount(text)
        return out

    @staticmethod
    def _clean_reply(out: dict) -> dict:
        """Only a known decision and a believable rupee figure get through to the negotiation rules."""
        decision, amount = out.get("decision"), out.get("amount_inr")
        if decision not in ("accept", "counter", "reject", "unclear"):
            decision = "unclear"
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not 1000 <= amount <= 10_000_000:
            amount = None
        return {"decision": decision, "amount_inr": amount}
