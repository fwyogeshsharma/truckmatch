"""Free-form posting -> the wording the parser understands.

parse_message only knows set phrases ("need truck", "truck chahiye", "gaadi khali"). A shipper who writes
"jaipur to kanpur 25ton truck needed for solar panel transportation" is not understood. Here the local model reads
the message and the code writes it again in the parser's own wording:

    "Need truck jaipur to kanpur 25 ton material solar panel"

The model is only a reader. Every value it names must appear in the user's own message (city, weight, material),
and the rewritten line goes through parse_message like any other message, so a wrong guess ends as "not
understood", never as a load with an invented route or weight.
"""
from __future__ import annotations

import json
import logging
import re

from .geo import ALIASES, CITIES, known
from .ingest import DATE_WORD, VEHICLE_NO, WEIGHT, parse_message

log = logging.getLogger(__name__)

PROMPT = """A truck booking message from India (English, Hindi or Hinglish). Read it and give JSON only.
kind: "load" if the writer has goods to move and needs a truck, "truck" if the writer has an empty truck and wants a
load, else "none".
For a load: origin, destination (cities exactly as written), weight_tonnes (number), truck_type (container, open body,
trailer, tanker, tipper, reefer or null), material (the goods, 1-3 words, or null).
For a truck: current_city (where the truck is), going_to (city it wants to go to, or null), capacity_tonnes (number or
null), truck_type.
Use null for anything not written. Do not guess.
Examples:
"jaipur to kanpur 25ton truck needed for solar pannal transportation" ->
{"kind": "load", "origin": "jaipur", "destination": "kanpur", "weight_tonnes": 25, "truck_type": null, "material": "solar panel"}
"my 32ft container is empty in pune, want load towards delhi" ->
{"kind": "truck", "current_city": "pune", "going_to": "delhi", "capacity_tonnes": null, "truck_type": "container"}
"how are you" -> {"kind": "none"}
Message: """


def looks_like_posting(text: str) -> bool:
    """Cheap check before spending a model call: a weight, or two known cities."""
    low = text.lower()
    if WEIGHT.search(text) or re.search(r"\d\s*(ton|t|mt|kg)\b", low):
        return True
    return cities_in(text) >= 2


def cities_in(text: str) -> int:
    """Known cities named in the text. Local tables only: known() would geocode every word over the network."""
    return sum(w in CITIES or w in ALIASES for w in re.findall(r"[a-z]+", text.lower()))


LOADISH = ["truck", "gaadi", "gadi", "load", "maal", "vehicle", "need", "chahiye", "required", "requirement"]


def _in(text_low: str, value) -> bool:
    return isinstance(value, str) and value.strip() != "" and value.strip().lower() in text_low


def _num(v) -> float | None:
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if 0 < n < 200 else None


def _weight_in_text(text: str, n: float) -> bool:
    nums = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)}
    return n in nums or n * 1000 in nums                  # "25 ton" or "25000 kg"


def canonical(text: str, reading: dict) -> str | None:
    """The parser's wording for what the model read, or None if any part is not backed by the user's own words."""
    low = text.lower()
    kind = reading.get("kind")
    tail = ""
    dm = DATE_WORD.search(text)
    if dm:
        tail += " " + dm.group(1)                         # the date words stay exactly as the user wrote them
    ttype = reading.get("truck_type")
    ttype = ttype.strip().lower() if isinstance(ttype, str) and _in(low, ttype) else ""
    if kind == "load":
        o, d, w = reading.get("origin"), reading.get("destination"), _num(reading.get("weight_tonnes"))
        if not (_in(low, o) and _in(low, d) and known(o) and known(d) and w and _weight_in_text(text, w)):
            return None
        mat = reading.get("material")
        mat = re.sub(r"[^a-z ]", "", mat.lower()).strip() if isinstance(mat, str) else ""
        mat = mat if mat and all(re.sub(r"[^a-z]", "", t)[:3] in low for t in mat.split()[:3]) else ""
        # a typo like "pannal" is fine: the first three letters of each word must be in the message
        return (f"Need truck {o.strip().lower()} to {d.strip().lower()} {w:g} ton {ttype}{tail}"
                + (f" material {mat}" if mat else "")).replace("  ", " ")
    if kind == "truck":
        c, g, cap = reading.get("current_city"), reading.get("going_to"), _num(reading.get("capacity_tonnes"))
        if not (_in(low, c) and known(c)):
            return None
        vm = VEHICLE_NO.search(text)
        line = f"Gaadi khali {ttype} at {c.strip().lower()}"
        if _in(low, g) and known(g):
            line += f" return {g.strip().lower()}"
        if cap and _weight_in_text(text, cap):
            line += f" {cap:g} ton"
        return (line + (f" {vm.group(1)}" if vm else "") + tail).replace("  ", " ")
    return None


def reparse(llm, text: str, sender: str = ""):
    """(kind, record, issue) like parse_message, but through the model when the rules found nothing.
    (None, None, None) if the model is off, slow, unsure, or the message is not a posting."""
    if not llm.online or not looks_like_posting(text):
        return None, None, None
    try:
        reading = json.loads(re.search(r"\{.*\}", llm._ask(PROMPT + text, as_json=True), re.S).group(0))
    except Exception as e:
        log.warning("posting rewrite failed: %s", e)
        return None, None, None
    line = canonical(text, reading) if isinstance(reading, dict) else None
    if not line:
        return None, None, None
    log.info("posting rewritten for the parser: %r -> %r", text, line)
    kind, rec, issue = parse_message(line, sender)
    if rec is not None:
        rec.notes = text[:200]                            # keep what the user really wrote
    return kind, rec, issue
