"""Language layer.

The LLM is used for two jobs only:
  * understand  - turn a free message ("kal Bhiwandi se Delhi 18 ton hai, rate?")
                  into structured fields;
  * speak       - phrase the engine's decision politely in the user's language.

Price decisions are never left to the LLM; they come from the pricing model and
the negotiation policy. This keeps the system auditable and hard to talk into
a bad deal.

If ANTHROPIC_API_KEY is set and the `anthropic` package is installed, Claude is
used. Otherwise rule-based parsing and templates are used, so everything runs
offline for testing.
"""
from __future__ import annotations

import json
import os
import re

HINGLISH = ["hai", "nahi", "kya", "kal", "gaadi", "gadi", "chahiye", "bhai", "haan", "ji", "rate kya",
            "kitna", "chalega", "theek", "thik", "khali", "maal", "bolo", "sahab", "hazar", "bhejo"]


def detect_language(text: str) -> str:
    if re.search(r"[ऀ-ॿ]", text):
        return "hi"
    low = text.lower()
    return "hinglish" if sum(w in re.findall(r"[a-z]+", low) or w in low for w in HINGLISH) >= 1 else "en"


def parse_amount(text: str) -> float | None:
    low = text.lower().replace(",", "").replace("₹", " ")
    m = re.search(r"(\d+(?:\.\d+)?)\s*(k|hazar|hajar|thousand|lakh|lac|l)?\b", low)
    if not m:
        return None
    x = float(m.group(1))
    u = m.group(2)
    if u in ("k", "hazar", "hajar", "thousand"):
        x *= 1000
    elif u in ("lakh", "lac", "l"):
        x *= 100000
    if x < 500:          # "85" most likely means 85 thousand in a freight chat
        x *= 1000
    return x


YES = ["ok", "okay", "yes", "haan", "ha ", "done", "chalega", "theek", "thik", "confirm", "agreed", "deal",
       "accept", "pakka", "hmm ok", "👍", "ji haan", "sure"]
NO = ["no", "nahi", "nahin", "busy", "not available", "cancel", "reject", "mat", "nai", "na "]


def classify_reply(text: str) -> tuple[str, float | None]:
    """Returns ('accept'|'counter'|'reject'|'unclear', amount)."""
    low = text.lower().strip()
    has = lambda words: any(re.search(rf"(?<![a-z]){re.escape(w.strip())}(?![a-z])", low) for w in words)
    amt = parse_amount(text)
    if amt and amt >= 1000:
        if has(YES) and not has(["chahiye", "do", "dedo", "lagega", "final", "minimum", "kam se kam"]):
            return "accept", amt
        return "counter", amt
    if has(NO):
        return "reject", None
    if has(YES):
        return "accept", None
    return "unclear", None


# ------------------------------------------------------------------ templates
T = {
    "en": {
        "carrier_offer": "Namaste {name}. A load is available near your truck {vehicle}: {origin} → {dest}, "
                         "{weight} t {material}, pickup {date}. Freight offered: ₹{price:,.0f} "
                         "(payment {terms}). No commission is taken from you. Shall I book it?",
        "carrier_counter": "Thank you. The best I can offer for this trip is ₹{price:,.0f}. "
                           "This is close to today's market rate for this lane. Shall I confirm?",
        "carrier_final": "₹{price:,.0f} is the final figure the shipper has approved. Reply OK to lock it.",
        "carrier_confirmed": "Booked ✅ {origin} → {dest} at ₹{price:,.0f}. Report for loading on {date} at "
                             "{shipper}. Contact: {phone}. Please share the driver's number.",
        "carrier_closed": "Understood, thank you. I will send you the next load on your route.",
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
        "carrier_offer": "Namaste {name} ji. Aapki gaadi {vehicle} ke paas load hai: {origin} → {dest}, "
                         "{weight} ton {material}, loading {date}. Bhada: ₹{price:,.0f} (payment {terms}). "
                         "Aapse koi commission nahi liya jayega. Book karein?",
        "carrier_counter": "Dhanyavaad. Is trip ke liye ₹{price:,.0f} de sakte hain. Aaj ke market rate ke "
                           "aas-paas hai. Confirm karein?",
        "carrier_final": "₹{price:,.0f} final hai, party ne approve kiya hai. Lock karne ke liye OK bhejiye.",
        "carrier_confirmed": "Booking pakki ✅ {origin} → {dest}, ₹{price:,.0f}. Loading {date} ko {shipper} "
                             "par. Contact: {phone}. Driver ka number bhej dijiye.",
        "carrier_closed": "Theek hai, dhanyavaad. Aapke route ka agla load aate hi bhejenge.",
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


class LLM:
    def __init__(self, model: str = "claude-sonnet-5-5"):
        self.client = None
        self.model = model
        if os.environ.get("ANTHROPIC_API_KEY"):
            try:
                import anthropic
                self.client = anthropic.Anthropic()
            except ImportError:
                self.client = None

    @property
    def online(self):
        return self.client is not None

    def speak(self, key: str, lang: str, **facts) -> str:
        """Fill the template. If Claude is available, let it polish the wording without changing facts."""
        text = T.get(lang, T["en"])[key].format(**facts)
        if not self.online:
            return text
        prompt = (f"Rewrite this WhatsApp message for an Indian {'truck owner' if key.startswith('carrier') else 'factory logistics manager'} "
                  f"in {'Hinglish (Roman script)' if lang == 'hinglish' else 'Hindi (Devanagari)' if lang == 'hi' else 'simple English'}. "
                  "Keep every number, name, date and place exactly as given. Polite, short, no new promises.\n\n" + text)
        r = self.client.messages.create(model=self.model, max_tokens=300,
                                        messages=[{"role": "user", "content": prompt}])
        return r.content[0].text.strip()

    def understand(self, text: str, kind: str) -> dict:
        """Structured extraction from a free message. kind = 'load' | 'truck' | 'reply'."""
        if not self.online:
            return {}
        schema = {
            "load": "origin, destination, weight_tonnes, truck_type, pickup_date (YYYY-MM-DD), material, budget_inr",
            "truck": "vehicle_no, truck_type, capacity_tonnes, current_city, available_date (YYYY-MM-DD), preferred_destinations (list)",
            "reply": "decision (accept|counter|reject|unclear), amount_inr",
        }[kind]
        r = self.client.messages.create(
            model=self.model, max_tokens=300,
            messages=[{"role": "user", "content":
                       f"Extract JSON with keys: {schema}. Use null when absent. Message:\n{text}\nJSON only."}])
        try:
            return json.loads(re.search(r"\{.*\}", r.content[0].text, re.S).group(0))
        except Exception:
            return {}
