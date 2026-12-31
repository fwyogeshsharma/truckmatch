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

import functools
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


@functools.lru_cache(maxsize=None)
def _word_re(w: str, norm: bool = True) -> re.Pattern:
    """A whole-word pattern, made once (there are more words than Python's own pattern cache holds)."""
    return re.compile(rf"(?<!{_B}){re.escape(normalize(w) if norm else w)}(?!{_B})")


def _has(low: str, words: list[str]) -> bool:
    return any(_word_re(w).search(low) for w in words)


def _relative(toks: list[str], a: dict) -> bool:
    """'do hazaar aur badha do' / '5000 extra': the figure is a difference, not a total."""
    near = toks[max(a["start"] - 1, 0):a["start"]] + toks[a["end"]:a["end"] + 1]
    return any(t in _REL for t in near)


# Owner questions on a phone call (didn't hear, wait, route, tonnes, ...): see owner_queries.py.


# A clear yes and a clear no in one reply: with people talking near the owner, one of them is often not his
# ("हाँ ठीक है भेज दो ... नहीं मुझे नहीं करना"). Not a "no" that is part of an answer: "खाली नहीं", "नहीं हो पाएगा
# इतने में" (a counter), "है ना" (a tag).
_CLEAR_YES = ["हां", "हांजी", "जी हां", "ठीक है", "चलेगा", "चलेगी", "पक्का", "भेज दो", "कर दो", "बुक कर दो", "ओके", "डन",
              "haan", "theek hai", "chalega", "pakka", "bhej do", "kar do", "ok", "okay"]
_CLEAR_NO = ["नहीं करना", "नहीं चाहिए", "नहीं जाना", "नहीं जाएगी", "नहीं जाएगा", "नहीं भाई", "नहीं जी", "नहीं नहीं",
             "मना", "मत भेजो", "मत करो", "रहने दो", "कैंसल",
             "nahi karna", "nahi chahiye", "nahi jana", "nahi bhai", "nahi ji", "nahi nahi", "mat bhejo", "rehne do"]


def yes_and_no(text: str) -> bool:
    """True when one reply says a clear yes and a clear no (or starts with a no and has a yes later)."""
    low = normalize(text).strip()
    low = re.sub(r"(?<![a-z0-9\u0900-\u097f])(hai|है)\s+(na|ना)\s*[?.!]*$", r"\1", low)
    starts_no = bool(re.match(r"(नहीं|नही|nahi|nahin|no)(?![a-z0-9\u0900-\u097f])", low))
    has_yes = _has(low, _CLEAR_YES)
    return has_yes and (_has(low, _CLEAR_NO) or starts_no)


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

# Phone calls: the spoken lines are not here. Each agent keeps its own (voice/agents/<agent>/script.py); T["voice"] is the
# TezzMax agent's, the default. An agent that talks differently sets Coordinator.llm.voice_script (see voice_for()).
from voice.agents.tezzmax.script import VOICE as _TEZZMAX_VOICE   # noqa: E402  (a plain dict: no heavy imports)

T["voice"] = dict(T["hinglish"], **_TEZZMAX_VOICE)

# The agent speaks of itself in the first person, and Hindi verbs show the speaker's gender: a female voice says
# "बोल रही हूँ", a male voice "बोल रहा हूँ". The lines above are written female; set_agent_gender("male") rewrites
# only those first-person endings ("आवाज़ नहीं आ रही" is about the line, not the speaker, and stays).
_VOICE_FEMALE = dict(T["voice"])
_MASCULINE = (("रही हूँ", "रहा हूँ"), ("ती हूँ", "ता हूँ"), ("ूँगी", "ूँगा"))


_gender = "female"


def _gendered(v):
    if isinstance(v, str) and _gender == "male":
        for f, m in _MASCULINE:
            v = v.replace(f, m)
    return v


def set_agent_gender(gender: str):
    """'female' or 'male': must match the voice the mouth uses (voice/call_settings.py AGENT_VOICE)."""
    global _gender
    _gender = gender
    for k, v in _VOICE_FEMALE.items():
        T["voice"][k] = _gendered(v)


def voice_for(overrides: dict | None) -> dict | None:
    """The spoken lines of an agent that talks differently: the default (TezzMax) lines, with the agent's own lines on top
    (in the voice's gender). None: the default lines."""
    return {**T["voice"], **{k: _gendered(v) for k, v in overrides.items()}} if overrides else None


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

    def _ask(self, prompt: str, as_json: bool = False, timeout: float | None = None, max_tokens: int = 300) -> str:
        """One prompt, one answer. Returns "" if the local model can't be reached."""
        if not self.local:
            r = self.client.messages.create(model=self.model, max_tokens=max_tokens,
                                            messages=[{"role": "user", "content": prompt}])
            return r.content[0].text
        body = {"model": self.model, "messages": [{"role": "user", "content": prompt}], "stream": False,
                "think": False, "keep_alive": "30m", "options": {"temperature": 0, "num_predict": max_tokens}}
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

    def pick_piece(self, text: str, asked: str, pieces: list[str]) -> int | None:
        """A reply mixed with people talking near the owner. Our rules cut out the pieces with important words (a yes, a
        no, a price, a question); the model only says which piece, if any, is the OWNER answering the agent.
        Returns 1..len(pieces), 0 (none: chatter or not sure), or None (no model / no answer)."""
        if not self.online or not pieces:
            return None
        listed = "\n".join(f"  {i} - {p}" for i, p in enumerate(pieces, 1))
        prompt = ("Phone call with an Indian truck owner about a freight load. People near him are talking too, so the "
                  "Hindi transcript mixes his words with their chatter.\n"
                  f"The agent said: {asked or '-'}\nTranscript: {text}\nPieces of it:\n{listed}\n"
                  "  0 - none: these are other people's chatter, or you are not sure\n"
                  "Which ONE piece is the owner answering the agent? "
                  'Answer as JSON: {"pick": <number>}')
        try:
            out = self._ask(prompt, as_json=True, timeout=CALL_TIMEOUT, max_tokens=12)
            n = int(json.loads(re.search(r"\{.*\}", out, re.S).group(0)).get("pick"))
        except Exception as e:                       # a call must carry on whatever the model does
            log.warning("piece picking failed: %s", e)
            return None
        return n if 0 <= n <= len(pieces) else None

    def match_term(self, text: str, terms: list[str]) -> str | None:
        """Second call: which of the booking terms answers the owner's question? Returns "part:<n>" (0-based), "related"
        (about this booking or the trip, but no term answers it), "unrelated", or None (no model / not sure). The model only
        picks: the agent then says our own fixed words for that term."""
        if not self.online or not terms:
            return None
        listed = "\n".join(f"  part:{i} - {t}" for i, t in enumerate(terms))
        prompt = ("A truck owner in India is on a phone call confirming a freight booking. The agent read him these booking "
                  f"terms:\n{listed}\nThe owner said this (Hindi, may be badly transcribed). Pick ONE answer:\n"
                  "  part:N - the term numbered N above answers his question (write the number, e.g. part:3)\n"
                  "  related - a question about this booking, the load, the truck, the trip or the payment that no term above answers\n"
                  "  unrelated - nothing to do with the booking (weather, cricket, family, chit-chat)\n"
                  f'Message: {text}\nAnswer as JSON: {{"answer": "..."}}')
        try:
            out = self._ask(prompt, as_json=True, timeout=CALL_TIMEOUT)
            got = str(json.loads(re.search(r"\{.*\}", out, re.S).group(0)).get("answer", "")).strip().lower()
        except Exception as e:                       # a call must carry on whatever the model does
            log.warning("term matching failed: %s", e)
            return None
        m = re.fullmatch(r"part\s*:?\s*<?\s*(\d+)\s*>?", got)              # "part:3", also "part:<3>"
        if m:
            return f"part:{m.group(1)}" if int(m.group(1)) < len(terms) else None
        return got if got in ("related", "unrelated") else None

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

    voice_script: dict | None = None        # this agent's own spoken lines (voice_for); None: the default (TezzMax) lines

    @property
    def voice(self) -> dict:
        return self.voice_script or T["voice"]

    def speak(self, key: str, lang: str, **facts) -> str:
        """Fill the template. If a model is available, let it polish the wording without changing facts."""
        facts["by"] = company_by(lang, facts.pop("company", ""))      # "" when the load has no company
        if lang == "voice":                                  # phone call: spoken Hindi, never rewritten by an LLM
            from .hindi import spoken_facts
            return self.voice[key].format(**spoken_facts(facts))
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
