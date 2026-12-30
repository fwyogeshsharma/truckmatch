"""Turn data in any common format into Load and Truck records.

Supported: .csv, .tsv, .xlsx/.xls, .json/.jsonl, and .txt (WhatsApp exports,
SMS dumps, call-transcript text). Column names are matched loosely, so
'Loading Point', 'From', 'Source' all become `origin`.

Every rejected row is returned with a reason instead of being silently dropped.
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

from .geo import normalise_city, known
from .schemas import Load, Truck

# ---------------------------------------------------------------- column aliases
FIELD_ALIASES = {
    "origin": ["origin", "from", "source", "loading point", "loading", "pickup", "pickup city",
               "from city", "load from", "dispatch from"],
    "destination": ["destination", "to", "dest", "unloading point", "unloading", "drop",
                    "drop city", "to city", "deliver to", "delivery city"],
    "weight_tonnes": ["weight_tonnes", "weight", "wt", "weight (mt)", "weight mt", "tonnage", "tons",
                      "tonnes", "qty (mt)", "load weight", "weight (tons)"],
    "weight_kg": ["weight kg", "weight (kg)", "kg"],
    "truck_type": ["truck_type", "truck type", "vehicle type", "vehicle", "gaadi", "body type",
                   "truck", "type"],
    "pickup_date": ["pickup_date", "pickup date", "loading date", "date", "dispatch date",
                    "required on", "required date"],
    "available_date": ["available_date", "available date", "available from", "availability",
                       "free from", "date"],
    "shipper_name": ["shipper_name", "shipper", "company", "factory", "consignor", "party",
                     "customer", "client"],
    "owner_name": ["owner_name", "owner", "transporter", "fleet owner", "truck owner", "name"],
    "phone": ["phone", "mobile", "contact", "phone no", "mobile no", "whatsapp", "contact no"],
    "material": ["material", "commodity", "goods", "item", "product", "cargo"],
    "budget_inr": ["budget_inr", "budget", "rate", "freight", "max rate", "offer", "price",
                   "freight (inr)", "amount"],
    "payment_terms_days": ["payment_terms_days", "payment terms", "credit days", "payment days"],
    "vehicle_no": ["vehicle_no", "vehicle no", "truck no", "registration", "reg no", "rc no",
                   "vehicle number", "truck number"],
    "capacity_tonnes": ["capacity_tonnes", "capacity", "capacity (mt)", "payload", "capacity tons"],
    "current_city": ["current_city", "current city", "location", "current location", "at",
                     "present location", "city"],
    "preferred_destinations": ["preferred_destinations", "preferred destinations", "return route",
                               "preferred route", "going towards", "destinations"],
    "min_rate_per_km": ["min_rate_per_km", "min rate per km", "rate per km", "per km"],
    "rating": ["rating", "score", "stars"],
    "trips_completed": ["trips_completed", "trips", "past trips", "trip count"],
    "kyc_verified": ["kyc_verified", "kyc", "verified"],
    "pickup_window_days": ["pickup_window_days", "flex days", "window"],
    "notes": ["notes", "remarks", "comment", "comments"],
}

TRUCK_TYPE_WORDS = [
    ("reefer", ["reefer", "refrigerated", "frozen", "cold chain", "chiller"]),
    ("tanker", ["tanker", "bulker", "liquid"]),
    ("tipper", ["tipper", "dumper", "tip"]),
    ("trailer", ["trailer", "flatbed", "flat bed", "low bed", "lowbed", "semi bed", "40ft", "40 ft"]),
    ("container", ["container", "sxl", "mxl", "closed", "32ft", "32 ft", "20ft", "20 ft",
                   "24ft", "24 ft", "box"]),
    ("lcv", ["lcv", "tata ace", "ace", "407", "pickup", "bolero", "dost", "chhota hathi", "mini"]),
    ("open_body", ["open", "khula", "half body", "full body", "taurus", "10 wheel", "12 wheel",
                   "14 wheel", "wheeler", "truck"]),
]


def normalise_truck_type(text) -> str:
    s = str(text or "").lower()
    for canonical, words in TRUCK_TYPE_WORDS:
        if canonical == s or any(w in s for w in words):
            return canonical
    return "open_body"


def _norm_col(c: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_\-./]", " ", str(c).strip().lower()))


def _map_columns(df: pd.DataFrame, wanted: list[str]) -> dict[str, str]:
    """Return {canonical_field: actual_column}. Exact alias match first, then containment."""
    cols = {_norm_col(c): c for c in df.columns}
    mapping = {}
    for f in wanted:
        aliases = [_norm_col(a) for a in FIELD_ALIASES.get(f, [f])]
        hit = next((cols[a] for a in aliases if a in cols and cols[a] not in mapping.values()), None)
        if hit is None:
            hit = next((orig for n, orig in cols.items()
                        if orig not in mapping.values() and any(len(a) > 3 and a in n for a in aliases)), None)
        if hit is not None:
            mapping[f] = hit
    return mapping


# ---------------------------------------------------------------- value parsers
def parse_date(v, ref: date | None = None) -> date | None:
    ref = ref or date.today()
    if v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v).strip().lower()
    if s in ("today", "aaj", "immediate", "now", "asap"):
        return ref
    if s in ("tomorrow", "kal", "tmrw", "tmr"):
        return ref + timedelta(days=1)
    if s in ("day after", "parso"):
        return ref + timedelta(days=2)
    s = re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s)
    try:
        from dateutil import parser as dp
        d = dp.parse(s, dayfirst=True, default=datetime(ref.year, ref.month, 1)).date()
        # '14 Dec' with no year parses into the current year; roll forward if already past.
        if not re.search(r"\d{4}", s) and d < ref - timedelta(days=30):
            d = d.replace(year=d.year + 1)
        return d
    except Exception:
        return None


def parse_weight(v) -> float | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).lower().replace(",", "")
    m = re.search(r"(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    x = float(m.group(1))
    if "kg" in s or x > 100:     # anything above 100 is assumed to be kg
        x = x / 1000
    return round(x, 2)


def parse_money(v) -> float | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    s = str(v).lower().replace(",", "").replace("₹", "").replace("rs", "").strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(k|thousand|lakh|lac|l)?\b", s)
    if not m:
        return None
    x = float(m.group(1))
    unit = m.group(2)
    if unit in ("k", "thousand"):
        x *= 1_000
    elif unit in ("lakh", "lac", "l"):
        x *= 100_000
    return round(x, 2)


def parse_phone(v) -> str:
    digits = re.sub(r"\D", "", str(v or ""))
    if digits.endswith(".0"):
        digits = digits[:-2]
    if len(digits) >= 10:
        return "+91" + digits[-10:]
    return digits


def _bool(v) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes", "y", "verified", "done")


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------- table readers
def read_table(path: str | Path) -> pd.DataFrame:
    p = Path(path)
    ext = p.suffix.lower()
    if ext == ".csv":
        return pd.read_csv(p)
    if ext == ".tsv":
        return pd.read_csv(p, sep="\t")
    if ext in (".xlsx", ".xlsm", ".xls"):
        sheets = pd.read_excel(p, sheet_name=None)
        return pd.concat(sheets.values(), ignore_index=True)
    if ext == ".jsonl":
        return pd.read_json(p, lines=True)
    if ext == ".json":
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):  # {"loads":[...]} or {"data":[...]}
            data = next((v for v in data.values() if isinstance(v, list)), [data])
        return pd.json_normalize(data)
    raise ValueError(f"Unsupported table format: {ext}")


def detect_kind(df: pd.DataFrame) -> str:
    """Guess whether a table holds loads or trucks."""
    cols = " ".join(_norm_col(c) for c in df.columns)
    truck_signals = ["vehicle no", "truck no", "capacity", "current", "available", "owner", "registration"]
    load_signals = ["destination", "unloading", "shipper", "consignor", "material", "commodity", "to"]
    t = sum(s in cols for s in truck_signals)
    l = sum(s in cols for s in load_signals)
    return "trucks" if t > l else "loads"


def df_to_loads(df: pd.DataFrame, source="table", ref: date | None = None):
    wanted = ["origin", "destination", "weight_tonnes", "weight_kg", "truck_type", "pickup_date",
              "shipper_name", "phone", "material", "budget_inr", "payment_terms_days",
              "pickup_window_days", "notes"]
    m = _map_columns(df, wanted)
    loads, issues = [], []
    for i, row in df.iterrows():
        g = lambda f: row[m[f]] if f in m else None
        origin, dest = normalise_city(g("origin")), normalise_city(g("destination"))
        w = parse_weight(g("weight_tonnes")) if "weight_tonnes" in m else None
        if w is None and "weight_kg" in m:
            kg = parse_weight(g("weight_kg"))
            w = kg if kg is None else (kg if kg < 100 else kg / 1000)
        d = parse_date(g("pickup_date"), ref)
        problems = []
        if not origin: problems.append("missing origin")
        if not dest: problems.append("missing destination")
        if w is None: problems.append("missing/invalid weight")
        if d is None: problems.append("missing/invalid pickup date")
        if origin and not known(origin): problems.append(f"unknown city '{origin}' (add to geo table)")
        if dest and not known(dest): problems.append(f"unknown city '{dest}' (add to geo table)")
        if problems:
            issues.append({"source": source, "row": int(i) + 2, "problems": problems})
            continue
        name = str(g("shipper_name") or "Unknown shipper")
        loads.append(Load(
            load_id=_new_id("L"),
            shipper_id="S-" + re.sub(r"\W", "", name.lower())[:12],
            shipper_name=name,
            phone=parse_phone(g("phone")),
            origin=origin, destination=dest, weight_tonnes=w,
            truck_type=normalise_truck_type(g("truck_type")),
            pickup_date=d,
            pickup_window_days=int(parse_money(g("pickup_window_days")) or 1),
            material=str(g("material") or "general"),
            budget_inr=parse_money(g("budget_inr")),
            payment_terms_days=int(parse_money(g("payment_terms_days")) or 0),
            notes=str(g("notes") or ""),
            source=source,
        ))
    return loads, issues


def df_to_trucks(df: pd.DataFrame, source="table", ref: date | None = None):
    wanted = ["vehicle_no", "owner_name", "phone", "truck_type", "capacity_tonnes", "current_city",
              "available_date", "preferred_destinations", "min_rate_per_km", "rating",
              "trips_completed", "kyc_verified", "notes"]
    m = _map_columns(df, wanted)
    trucks, issues = [], []
    for i, row in df.iterrows():
        g = lambda f: row[m[f]] if f in m else None
        city = normalise_city(g("current_city"))
        cap = parse_weight(g("capacity_tonnes"))
        d = parse_date(g("available_date"), ref) or (ref or date.today())
        problems = []
        if not city: problems.append("missing current city")
        elif not known(city): problems.append(f"unknown city '{city}' (add to geo table)")
        if cap is None: problems.append("missing/invalid capacity")
        if problems:
            issues.append({"source": source, "row": int(i) + 2, "problems": problems})
            continue
        prefs_raw = g("preferred_destinations")
        prefs = [normalise_city(x) for x in re.split(r"[,/;|]| or ", str(prefs_raw or "")) if x.strip()
                 and str(x).strip().lower() != "nan"]
        name = str(g("owner_name") or "Unknown owner")
        rating = parse_money(g("rating"))
        trucks.append(Truck(
            truck_id=_new_id("T"),
            owner_id="O-" + re.sub(r"\W", "", name.lower())[:12],
            owner_name=name,
            phone=parse_phone(g("phone")),
            vehicle_no=str(g("vehicle_no") or "").upper().replace(" ", ""),
            truck_type=normalise_truck_type(g("truck_type")),
            capacity_tonnes=cap,
            current_city=city,
            available_date=d,
            preferred_destinations=prefs,
            min_rate_per_km=parse_money(g("min_rate_per_km")),
            rating=rating if rating is not None else 4.0,
            trips_completed=int(parse_money(g("trips_completed")) or 0),
            kyc_verified=_bool(g("kyc_verified")),
            notes=str(g("notes") or ""),
            source=source,
        ))
    return trucks, issues


# ---------------------------------------------------------------- free text (WhatsApp / SMS)
WA_LINE = re.compile(r"^\[?(\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}),?\s*(\d{1,2}:\d{2}(?:\s*[ap]m)?)\]?\s*[-–]?\s*([^:]+):\s*(.*)$",
                     re.I)
TRUCK_WORDS = ["gaadi khali", "gadi khali", "khali", "empty", "truck available", "vehicle available",
               "available truck", "need load", "load chahiye", "return load", "gaadi available"]
LOAD_WORDS = ["load available", "need truck", "need vehicle", "truck chahiye", "gaadi chahiye",
              "requirement", "urgent load", "load hai", "maal"]
VEHICLE_NO = re.compile(r"\b([A-Z]{2}\s?\d{1,2}\s?[A-Z]{1,3}\s?\d{3,4})\b", re.I)
PHONE = re.compile(r"(?:\+?91[\s-]?)?([6-9]\d{9})")

# ---------------------------------------------------------------- feedback detection
FEEDBACK_WORDS_POS = ["good", "great", "excellent", "best", "bahut accha", "accha", "badiya", "badhiya",
                      "superb", "amazing", "perfect", "happy", "satisfied", "on time", "smooth"]
FEEDBACK_WORDS_NEG = ["bad", "worst", "terrible", "late", "delay", "delayed", "kharab", "bura",
                      "cheating", "fraud", "rude", "damaged", "problem", "issue", "not good",
                      "disappointed", "poor", "slow"]
STAR_PATTERN = re.compile(
    r"(?:rating|rate|stars?|feedback)\s*[:\-]?\s*(\d)\s*(?:/\s*5|stars?)?|"
    r"(\d)\s*(?:/\s*5\s*)?(?:stars?|rating)|"
    r"(\d)\s*/\s*5",
    re.I,
)
FEEDBACK_TRIGGER = re.compile(
    r"\b(?:feedback|rating|rate|review|stars?|experience)\b",
    re.I,
)


def parse_feedback(text: str) -> tuple[int, str] | None:
    """Detect a feedback/rating message.

    Returns ``(score 1-5, comment)`` or ``None`` if the message is not feedback.
    """
    low = text.lower().strip()

    # Must contain at least one feedback signal
    has_trigger = bool(FEEDBACK_TRIGGER.search(low))
    has_pos = any(re.search(rf"\b{re.escape(w)}\b", low) for w in FEEDBACK_WORDS_POS)    # "goods" is not "good"
    has_neg = any(re.search(rf"\b{re.escape(w)}\b", low) for w in FEEDBACK_WORDS_NEG)
    if not (has_trigger or has_pos or has_neg):
        return None

    # Also reject messages that look like load/truck requirements, or a route rate ("rate 42000" is no 4-star rating)
    if any(w in low for w in LOAD_WORDS) or any(w in low for w in TRUCK_WORDS) or find_money(text):
        return None

    # A question ("kitna rate hai?", "what is the rate") asks something: not feedback, unless it gives stars
    m = STAR_PATTERN.search(text)
    if not m and ("?" in text or re.search(r"\b(kitna|kitne|kitni|kya|kaun|kab|kaise|how|what|which|when)\b", low)):
        return None

    # Try to extract an explicit star rating
    if m:
        score = int(next(g for g in m.groups() if g is not None))
        score = max(1, min(5, score))
        return score, text.strip()

    # Infer score from sentiment words
    if has_pos and not has_neg:
        return 5, text.strip()
    if has_neg and not has_pos:
        return 2, text.strip()
    if has_pos and has_neg:
        return 3, text.strip()

    # Has trigger word but no clear sentiment — ask for a number?
    # For now, treat as neutral positive if trigger word is present
    if has_trigger:
        return 4, text.strip()

    return None


ROUTE = re.compile(r"([a-z][a-z .]{2,25}?)\s*(?:to|se|->|–|-|>)\s*([a-z][a-z .]{2,25})", re.I)
WEIGHT = re.compile(r"(\d+(?:\.\d+)?)\s*(t|ton|tons|tonne|tonnes|mt|kg)\b", re.I)
DATE_WORD = re.compile(r"\b(today|aaj|tomorrow|kal|tmrw|parso|\d{1,2}(?:st|nd|rd|th)?\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|\d{1,2}[/.-]\d{1,2}(?:[/.-]\d{2,4})?)\b", re.I)
# Goods named anywhere in a posting ("delhi to meerut 12 ton paint"). Longest first: "auto parts" before "parts".
GOODS = sorted({
    "paint", "paints", "steel", "iron", "furniture", "cement", "tiles", "marble", "granite", "bricks", "sand", "coal",
    "rice", "wheat", "sugar", "grain", "dal", "pulses", "spices", "onion", "potato", "vegetables", "fruits", "milk",
    "edible oil", "oil", "fmcg", "beverages", "bottles", "cartons", "pharma", "pharma cartons", "medicines", "medicine",
    "chemicals", "fertilizer", "fertiliser", "seeds", "cattle feed", "paper", "paper rolls", "cardboard", "packaging",
    "plastic", "plastic granules", "cables", "pipes", "machinery", "machine", "auto parts", "spare parts", "tyres",
    "electronics", "appliances", "glass", "scrap", "timber", "wood", "plywood", "textiles", "textile", "garments",
    "cotton", "yarn", "yarn bales", "solar panel", "solar panels", "building material", "sanitary", "ceramics",
    "household", "household goods", "parcel", "parcels", "solar structure", "solar structures", "wire", "wires",
    "putty", "wall putty", "paint and putty", "primer", "distemper", "emulsion", "enamel",
}, key=len, reverse=True)
_GOODS_KEY = re.compile(r"\b(?:material|maal|mal|goods|saman|samaan|item|items|commodity)\b\s*[:\-]?\s*([a-z][a-z ]{0,40})")
_NOT_GOODS = {"ka", "ki", "ke", "hai", "he", "h", "hain", "ka", "load", "ton", "tons", "t", "mt", "kg", "truck", "gaadi",
              "gadi", "chahiye", "chaiye", "need", "needed", "for", "the", "a", "of", "and", "with", "in", "to", "se",
              "today", "aaj", "tomorrow", "kal", "tmrw", "parso", "is", "are", "bhejna", "jana", "le", "jaana",
              "weight", "wajan", "vajan", "was", "will", "be"}
_GOODS_LEAD = {"is", "are", "hai", "he", "h", "hain", "will", "be", "=", "naam", "name", "type", "ka", "ki", "ke", "mein", "me"}
# Truck words that name a type. Bare "truck" / "wheeler" do not: "need truck" says nothing about the body.
TYPE_GIVEN = [w for _, ws in TRUCK_TYPE_WORDS for w in ws if w not in ("truck", "wheeler")]


def find_material(text: str) -> str:
    """The goods in a posting: after "material / maal / goods ..." (any goods), else a known goods name anywhere.
    "paint ka maal hai" -> "paint"; "material paint kal" -> "paint"; nothing -> "general"."""
    low = text.lower()
    m = _GOODS_KEY.search(low)
    if m:
        words = []
        for w in m.group(1).split():
            if not words and w in _GOODS_LEAD:                 # "material is putty", "maal ka naam tiles"
                continue
            if w in _NOT_GOODS or w in TYPE_GIVEN or DATE_WORD.fullmatch(w) or len(words) == 3:
                break
            words.append(w)
        if words:
            return " ".join(words)
    return next((g for g in GOODS if re.search(rf"\b{re.escape(g)}\b", low)), "general")


def missing_for_load(text: str, material: str | None = None) -> list[str]:
    """What a load posted in the chat still needs, besides route and weight: truck type, loading date, goods."""
    low, out = text.lower(), []
    if not any(re.search(rf"\b{re.escape(w)}\b", low) for w in TYPE_GIVEN):
        out.append("truck type missing")
    if not DATE_WORD.search(text):
        out.append("date missing")
    if (material or find_material(text)) in ("general", ""):
        out.append("goods missing")
    return out


MONEY = re.compile(r"(?:rate|budget|freight|price|bhada|bhaada|bhara|kiraya|rs\.?|₹|inr|offer)\s*[:\-]?\s*(\d[\d,]*(?:\.\d+)?(?:\s*(?:k|lakh|lac)(?![a-z]))?)", re.I)
# The price the user gives for the route, written any common way: "rate 40000", "₹40,000", "40k", "1.1 lakh",
# "40,000 rs", "40000 rupees", or a bare round amount "... paint 40000". Never a phone number, a date or a weight.
_MONEY_AFTER = re.compile(r"(?<![\d/.\-])(\d[\d,]*(?:\.\d+)?)\s*(k|hazar|hazaar|hajar|thousand|lakh|lac|rs\.?|rupees?|rupaye|rupay|/-|₹)(?![a-z])", re.I)
_MONEY_BARE = re.compile(r"(?<![\d/.\-:+])(\d{1,3}(?:,\d{2,3})+|\d{4,7})(?![\d/.\-:])(?!\s*(?:kg|ton|tonne|t\b|mt|ft|feet|wheel|chakka|km))", re.I)


def find_money(text: str) -> float | None:
    """The route price in a chat message, in rupees, or None."""
    for rx in (MONEY, _MONEY_AFTER):
        m = rx.search(text or "")
        if m:
            unit = (m.group(2) if rx is _MONEY_AFTER else "") or ""
            unit = "k" if unit.lower() in ("hazar", "hazaar", "hajar", "thousand") else unit
            v = parse_money(m.group(1) + (unit if unit.lower() in ("k", "lakh", "lac") else ""))
            if v and v >= 1000:
                return v
    for m in _MONEY_BARE.finditer(text or ""):
        v = parse_money(m.group(1))
        if v and v >= 1000 and not (2020 <= v <= 2040 and "," not in m.group(1)):     # not a year
            return v
    return None


def _first_city_after(text: str, keywords: list[str]) -> str:
    for k in keywords:
        m = re.search(rf"{k}\s+([a-z]+(?:\s[a-z]+)?)", text, re.I)
        if m:
            for cand in (m.group(1), m.group(1).split()[0]):
                if known(cand):
                    return normalise_city(cand)
    return ""


def parse_message(text: str, sender: str = "", ref: date | None = None):
    """Parse one free-text message. Returns ('load'|'truck'|None, record|None, issue|None)."""
    ref = ref or date.today()
    low = text.lower()
    is_truck = any(w in low for w in TRUCK_WORDS) or bool(VEHICLE_NO.search(text))
    is_load = any(w in low for w in LOAD_WORDS)
    if is_truck and is_load:
        is_truck = bool(VEHICLE_NO.search(text)) and "need truck" not in low
    if not (is_truck or is_load):
        return None, None, None

    phone = parse_phone(PHONE.search(text).group(1)) if PHONE.search(text) else parse_phone(sender)
    dm = DATE_WORD.search(text)
    d = parse_date(dm.group(1) if dm else None, ref) or ref
    wm = WEIGHT.search(text)
    w = None
    if wm:
        w = float(wm.group(1)) / (1000 if wm.group(2).lower() == "kg" else 1)
    ttype = normalise_truck_type(low)

    if is_load:
        origin = dest = ""
        for rm in ROUTE.finditer(text):
            a, b = rm.group(1).strip().split()[-1], rm.group(2).strip().split()[0]
            if known(a) and known(b):
                origin, dest = normalise_city(a), normalise_city(b)
                break
        if not (origin and dest):
            return "load", None, {"source": "text", "text": text[:120], "problems": ["route not understood"]}
        if w is None:
            return "load", None, {"source": "text", "text": text[:120], "problems": ["weight missing"]}
        return "load", Load(
            load_id=_new_id("L"), shipper_id="S-" + re.sub(r"\W", "", sender.lower())[:12] or "wa",
            shipper_name=sender or "WhatsApp shipper", phone=phone, origin=origin, destination=dest,
            weight_tonnes=w, truck_type=ttype, pickup_date=d,
            budget_inr=find_money(text),
            material=find_material(text),
            notes=text[:200], source="whatsapp"), None

    # truck message
    city = _first_city_after(text, ["at", "in", "from", "currently", "location", "khali"])
    if not city:
        city = next((normalise_city(t) for t in re.findall(r"[a-z]+", low) if known(t)), "")
    prefs = []
    pm = re.search(r"(?:return|towards|going|for|side|route)\s*[:\-]?\s*([a-z ,/]+)", low)
    if pm:
        prefs = [normalise_city(t) for t in re.findall(r"[a-z]+", pm.group(1)) if known(t)]
    if not city:
        return "truck", None, {"source": "text", "text": text[:120], "problems": ["truck location not understood"]}
    vm = VEHICLE_NO.search(text)
    cap = w
    if cap is None:
        cap = {"container": 15, "open_body": 20, "trailer": 28, "tanker": 20, "reefer": 10,
               "tipper": 25, "lcv": 2}[ttype]
    return "truck", Truck(
        truck_id=_new_id("T"), owner_id="O-" + re.sub(r"\W", "", sender.lower())[:12] or "wa",
        owner_name=sender or "WhatsApp owner", phone=phone,
        vehicle_no=vm.group(1).upper().replace(" ", "") if vm else "", truck_type=ttype,
        capacity_tonnes=cap, current_city=city, available_date=d,
        preferred_destinations=[p for p in prefs if p != city], notes=text[:200], source="whatsapp"), None


def read_text(path: str | Path, ref: date | None = None):
    """Parse a WhatsApp chat export or a plain file with one message per line/paragraph."""
    raw = Path(path).read_text(encoding="utf-8", errors="ignore")
    messages, cur = [], None
    for line in raw.splitlines():
        m = WA_LINE.match(line.strip())
        if m:
            if cur: messages.append(cur)
            cur = {"sender": m.group(3).strip(), "text": m.group(4)}
        elif line.strip():
            if cur is None:
                cur = {"sender": "", "text": line}
            elif WA_LINE.match(line) is None and not cur["sender"]:
                messages.append(cur); cur = {"sender": "", "text": line}
            else:
                cur["text"] += " " + line.strip()
    if cur: messages.append(cur)

    loads, trucks, issues = [], [], []
    for msg in messages:
        kind, rec, issue = parse_message(msg["text"], msg["sender"], ref)
        if issue: issues.append(issue)
        elif kind == "load": loads.append(rec)
        elif kind == "truck": trucks.append(rec)
    return loads, trucks, issues


# ---------------------------------------------------------------- one entry point
def ingest(path: str | Path, kind: str | None = None, ref: date | None = None):
    """Read any supported file. Returns (loads, trucks, issues)."""
    p = Path(path)
    if p.suffix.lower() in (".txt", ".text", ".log"):
        return read_text(p, ref)
    df = read_table(p)
    kind = kind or detect_kind(df)
    if kind == "trucks":
        t, iss = df_to_trucks(df, source=p.name, ref=ref)
        return [], t, iss
    l, iss = df_to_loads(df, source=p.name, ref=ref)
    return l, [], iss


def ingest_folder(folder: str | Path, ref: date | None = None):
    loads, trucks, issues = [], [], []
    for p in sorted(Path(folder).iterdir()):
        if p.suffix.lower() in (".csv", ".tsv", ".xlsx", ".xls", ".xlsm", ".json", ".jsonl", ".txt"):
            l, t, i = ingest(p, ref=ref)
            loads += l; trucks += t; issues += i
    return loads, trucks, issues
