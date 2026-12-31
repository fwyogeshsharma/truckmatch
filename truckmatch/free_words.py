"""The truck is not free now: what the owner said about it, and the 2-3 short questions the agent asks.

    read(text, now)  ->  status, where the truck is / is going / will be empty, when it will be free (a time window), return
                         load yes / no, a call-back time. Rules only: word lists, the town table (places.py) and a table of
                         Hindi time words. Nothing is guessed: a value is kept only when the owner's words name it.
    FreeTalk         ->  the questions after "गाड़ी खाली नहीं है": where (route), when free, return load; at most 3, never the
                         same one twice, stops when he is busy or says nothing new twice; then one closing line that says
                         back what was noted.

The time windows and confidences are starting values (docs/truck-availability-research.md, marked "guess" there): tune them
against what trucks really did.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time as dtime, timedelta
from zoneinfo import ZoneInfo

from . import places
from .hindi import _num, amount_to_hindi_words, normalize, tokens

IST = ZoneInfo("Asia/Kolkata")
HORIZON_DAYS = 30                       # a free time further than this is kept as words only, never listed

STATUSES = ("free_now", "loading", "on_trip", "unloading_wait", "repair", "no_driver", "booked_elsewhere", "free_later",
            "unknown", "inactive")


def _words(items: str) -> list[str]:
    """'a b|c d' -> the phrases, each in the same spelling as tokens() gives."""
    return [" ".join(tokens(p)) for p in items.split("|") if p.strip()]


def _has(s: str, phrases: list[str]) -> bool:
    return any(f" {p} " in s for p in phrases)


def _first(s: str, phrases: list[str]) -> int:
    hits = [s.find(f" {p} ") for p in phrases if f" {p} " in s]
    return min(hits) if hits else -1


# ------------------------------------------------------------------ what state the truck is in (checked in this order)
STATUS_WORDS = [
    ("inactive", _words("बेच दी|बेच दिया|बेच दिए|bech di|bech diya|गाड़ी बंद है|गाड़ी बंद कर दी|ट्रक बंद है|gaadi band hai|gadi band hai|"
                        "काम बंद कर दिया|kaam band kar diya")),
    ("booked_elsewhere", _words("बुक हो गई|बुक हो गयी|बुक हो चुकी|बुक है|book ho gayi|book ho gai|book hai|booked|बुकिंग हो गई|"
                                "दूसरी पार्टी|दूसरे की|doosri party|dusri party|दूसरा माल लग गया|एडवांस ले लिया|advance le liya|"
                                "कॉन्ट्रैक्ट में|contract me|contract mein|अटैच है|attach hai|फिक्स है|fix hai")),
    ("repair", _words("गैराज|garage|गेराज|वर्कशॉप|workshop|मिस्त्री|mistri|रिपेयर|repair|खराब|kharab|टायर|tyre|tire|पंक्चर|puncture|"
                      "इंजन|engine|एक्सीडेंट|accident|सर्विस में|service me|service mein|पासिंग|passing|बॉडी का काम|body ka kaam")),
    ("no_driver", _words("ड्राइवर नहीं|ड्राइवर नही|driver nahi|driver nahin|ड्राइवर छुट्टी|driver chutti|driver chhutti|ड्राइवर घर|"
                         "driver ghar|ड्राइवर गांव|driver gaon|ड्राइवर भाग|driver bhag|ड्राइवर नहीं है|ड्राइवर बीमार|driver bimar")),
    ("unloading_wait", _words("अनलोडिंग|unloading|अनलोड हो|unload ho|अनलोड होने|लाइन में|line me|line mein|लाइन लगी|line lagi|"
                              "माल उतर|maal utar|mal utar|उतर रहा|उतर रही|उतर नहीं|नंबर नहीं आया|number nahi aaya|खाली हो रही|"
                              "khali ho rahi")),
    ("loading", _words("लोडिंग|loading|लोड हो रही|लोड हो रहा|load ho rahi|load ho raha|भर रहे|भर रहा|भरा जा रहा|माल भर रहा|"
                       "maal bhar raha|bhar rahe")),
    ("on_trip", _words("लगी हुई|लगी है|lagi hui|lagi hai|माल भरा|maal bhara|mal bhara|भरी हुई|भरी है|bhari hai|bhari hui|लोड है|"
                       "load hai|लोडेड|loaded|रास्ते में|raste me|raste mein|रास्ते पर|जा रही|ja rahi|jaa rahi|जा रहा|ja raha|"
                       "निकली|nikli|निकल गई|nikal gayi|चल रही|chal rahi|ट्रिप|trip|गई है|गयी है|gayi hai|gai hai|गाड़ी गई|"
                       "पहुंचने वाली|pahunchne wali|बाहर गई|bahar gayi")),
    ("free_later", _words("खाली होगी|खाली हो जाएगी|खाली हो जायेगी|खाली होकर|खाली होगा|खाली हो जाएगा|khali hogi|khali ho jayegi|"
                          "khali hokar|khali hoga|फ्री होगी|फ्री हो जाएगी|free hogi|free ho jayegi|free hokar")),
]
NOT = _words("नहीं|नही|nahi|nahin|na")
UNKNOWN_WHEN = _words("पता नहीं|पता नही|मालूम नहीं|मालूम नही|pata nahi|pata nahin|malum nahi|maloom nahi|कह नहीं सकते|"
                      "keh nahi sakte|बता नहीं सकते|bata nahi sakte|अभी नहीं बता|कुछ पता नहीं|abhi kuch pata nahi|"
                      "कोई पता नहीं|koi pata nahi|don t know")
RETURN = _words("वापसी|वापसी में|wapsi|vapsi|वापस|wapas|vapas|रिटर्न|return|लौटते|लौटती")
YES = _words("हां|हाँ|han|haan|ha|जी|ji|जी हां|हां जी|चाहिए|chahiye|chaiye|चाहिये|मिल जाए|mil jaye|mil jaaye|दिला दो|dila do|"
             "दिलवा दो|ठीक है|theek hai|thik hai|बिल्कुल|bilkul|ज़रूर|जरूर|jarur|zaroor|बताना|batana|देख लो|dekh lo|हो तो|ho to")
NO = _words("नहीं|नही|nahi|nahin|ना|no|मत|mat|जरूरत नहीं|ज़रूरत नहीं|नहीं चाहिए|nahi chahiye|अपना माल|apna maal|माल है")
STOP = _words("बिजी|busy|बाद में|baad me|baad mein|फोन रखो|phone rakho|फोन रखिए|अरे यार|are yaar|कितना पूछोगे|kitna puchoge|"
              "बस करो|bas karo|टाइम नहीं|time nahi|गाड़ी चला रहा|gaadi chala raha|drive kar raha|ड्राइव कर रहा|"
              "मीटिंग में|meeting me|बाद में बात|बाद में करो|परेशान|pareshan|dimag mat")
CALL_BACK = _words("फोन करना|फोन कर लेना|फोन करो|फोन करिए|फ़ोन करना|कॉल करना|कॉल कर लेना|कॉल करो|कॉल करिए|call karna|"
                   "call kar lena|call karo|call kariye|phone karna|phone kar lena|phone karo|बात करना|बात कर लेना|baat karna")
PAST = _words("था|थी|थे|हुई थी|गई थी|हो गई थी|tha|thi|the|hui thi|gayi thi")


def status_of(text: str) -> str:
    """The truck's state named in the words; "unknown" if none. A word with "नहीं" right after it does not count
    ("लोडिंग नहीं हुई"), unless the word itself carries the "नहीं" ("ड्राइवर नहीं है")."""
    s = f" {' '.join(tokens(text))} "
    for status, words in STATUS_WORDS:
        for w in words:
            i = s.find(f" {w} ")
            if i < 0:
                continue
            after = s[i + len(w) + 2:].split()[:2]
            if any(n in after for n in NOT) and not any(n in w.split() for n in NOT):
                continue
            return status
    return "unknown"


# ------------------------------------------------------------------ the towns: where it is, where it goes, where it empties
_SE = {"से", "se"}
_TO = {"जा", "jaa", "ja", "जाएगी", "जायेगी", "jayegi", "jaegi", "जाएगा", "jayega", "तरफ", "taraf", "लिए", "liye", "तक", "tak",
       "को", "ko", "निकली", "nikli", "गई", "गयी", "gayi", "gai", "जानी", "jaani", "जाना", "jana", "पहुंचेगी", "पहुंचने", "pahunchegi"}
_OF = {"की", "के", "ki", "ke"}
_IN = {"में", "मे", "me", "mein", "पे", "pe", "पर", "par", "पास", "paas", "के"}
_FREE = {"खाली", "khali", "उतर", "उतरेगी", "utar", "utregi", "उतरेगा", "अनलोड", "unload", "अनलोडिंग", "unloading", "फ्री", "free",
         "डिलीवरी", "delivery"}
_NOW = {"है", "hai", "खडी", "khadi", "खडा", "khada", "लोड", "load", "लोडिंग", "loading", "गैराज", "garage", "वर्कशॉप", "workshop",
        "रुकी", "ruki", "हूं", "hun", "हैं"}


def towns(text: str) -> dict:
    """The towns in the words and what they are: {"from", "to", "free", "now", "loose": [...], "region"} (table keys).
    "आगरा से सूरत जा रही" -> from agra, to surat; "जयपुर में खाली होगी" -> free jaipur; "लखनऊ में खड़ी है" -> now lucknow.
    A state ("पंजाब गई है") is a region, never a point."""
    words = places.fold(text).split()
    found = places.find(text)
    out = {"from": "", "to": "", "free": "", "now": "", "loose": [], "region": ""}
    for k, f in enumerate(found):
        nxt = words[f["end"]:f["end"] + 3]
        if f["kind"] == "state":
            out["region"] = out["region"] or f["key"]
            continue
        role = ""
        if nxt[:1] and nxt[0] in _SE:
            role = "from"
        elif nxt[:1] and nxt[0] in _TO or nxt[:1] and nxt[0] in _OF and nxt[1:2] and nxt[1] in _TO:   # "की तरफ", "के लिए"
            role = "to"
        elif nxt[:1] and nxt[0] in _IN:
            rest = nxt[1:]
            role = "free" if any(w in _FREE for w in rest) else "now" if any(w in _NOW for w in rest) or not rest else "now"
        elif nxt[:1] and nxt[0] in _FREE:
            role = "free"
        elif k > 0 and found[k - 1]["end"] + 1 == f["start"] and words[found[k - 1]["end"]] in _SE:
            role = "to"                                     # "आगरा से सूरत" (nothing after सूरत)
        if role and not out[role]:
            out[role] = f["key"]
        elif not role:
            out["loose"].append(f["key"])
    if out["from"] and not out["to"] and out["loose"]:
        out["to"] = out["loose"].pop(0)
    return out


# ------------------------------------------------------------------ when it will be free: Hindi time words -> a window
_PART = [  # part of the day: (words, start hour, likely hour, end hour); रात ends at 6 the next morning
    (_words("सुबह|subah|subha|सवेरे|savere|सुबह सुबह"), 6, 10, 12, "सुबह"),
    (_words("दोपहर|dopahar|dopehar|dupahar"), 11, 14, 16, "दोपहर"),
    (_words("शाम|sham|shaam"), 16, 19, 21, "शाम"),
    (_words("रात|raat|rat"), 20, 23, 30, "रात"),
]
_DAY_WORDS = [  # (words, days from today, confidence, how it is said back)
    (_words("नरसों|अतरसों|narso|narson|atarso|atarson"), 3, 0.45, "नरसों"),
    (_words("परसों|परसो|parso|parson|parsoon|parsun"), 2, 0.5, "परसों"),
    (_words("कल|kal|kl"), 1, 0.55, "कल"),
    (_words("आज|aaj|aj"), 0, 0.6, "आज"),
]
_WEEKDAYS = [_words("सोमवार|somvar|somwar|monday"), _words("मंगलवार|mangalvar|mangalwar|मंगल|tuesday"),
             _words("बुधवार|budhvar|budhwar|wednesday"), _words("गुरुवार|बृहस्पतिवार|guruvar|guruwar|thursday"),
             _words("शुक्रवार|shukravar|shukrawar|friday"), _words("शनिवार|shanivar|shaniwar|saturday"),
             _words("रविवार|इतवार|ravivar|raviwar|itvar|itwar|sunday")]
_WEEKDAY_HI = ["सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार"]
_NEXT_WEEK = _words("अगले हफ्ते|अगले हफ़्ते|अगले सप्ताह|agle hafte|agle week|next week|अगला हफ्ता")
_WEEK = _words("हफ्ते|हफ्ता|हफ़्ते|हफ़्ता|सप्ताह|hafte|hafta|week")
_MONTH = _words("महीना|महीने|महीनों|mahina|mahine|month|होली के बाद|दिवाली के बाद|दीवाली के बाद|छठ के बाद|holi ke baad|"
                "diwali ke baad|chhath ke baad")
_DAYS = _words("दिन|din|दिनों")
_HOURS = _words("घंटे|घंटा|ghante|ghanta|थोड़ी देर|thodi der|थोडी देर")
_SOON = _words("जल्दी|jaldi|जल्द|jald")
_DATE = _words("तारीख|tarikh|tareekh|तारिख|date")
_TAK = _words("तक|tak")
_MAYBE = _words("शायद|shayad|हो सकता|ho sakta|लगभग|lagbhag|करीब|kareeb|अंदाजा|andaza|देखो|dekho")
_SURE = _words("पक्का|pakka|पक्की|pakki|confirm|कन्फर्म|पूरा पक्का")


def _at(day: date, hour: float) -> datetime:
    return datetime.combine(day, dtime(0, 0), tzinfo=IST) + timedelta(hours=hour)


def _number_before(toks: list[str], i: int) -> list[float]:
    """The numbers right before position i ("दो तीन दिन" -> [2, 3]; "5 तारीख" -> [5])."""
    out = []
    j = i - 1
    while j >= 0 and len(out) < 2:
        n = _num(toks[j])
        if n is None:
            if toks[j] in ("-", "या", "ya", "से", "se"):
                j -= 1
                continue
            break
        out.insert(0, n)
        j -= 1
    return out


def when(text: str, now: datetime | None = None) -> dict | None:
    """The free time in the words as a window: {"from", "likely", "to" (datetimes, IST), "conf", "say" (said back in Hindi),
    "raw"}; {"unknown": True} for "पता नहीं"; {"beyond": True, ...} for a month or more (kept as words, not listed);
    {"past": True} for "कल खाली हुई थी" (probably taken again); None when no time is named."""
    now = (now or datetime.now(IST)).astimezone(IST)
    today = now.date()
    toks = tokens(text)
    s = f" {' '.join(toks)} "
    if _has(s, UNKNOWN_WHEN):
        return {"unknown": True, "raw": text}
    out = None
    if _has(s, _MONTH):
        return {"beyond": True, "conf": 0.2, "raw": text, "say": ""}
    di = next((i for i, t in enumerate(toks) if t in _DATE), -1)
    if di > 0 and _number_before(toks, di):
        n = int(_number_before(toks, di)[-1])
        if 1 <= n <= 31:
            day = None
            for add in (0, 1, 2):                                # this month, else the next one
                y, m = today.year + (today.month - 1 + add) // 12, (today.month - 1 + add) % 12 + 1
                try:
                    d = date(y, m, n)
                except ValueError:
                    continue
                if d >= today:
                    day = d
                    break
            if day:
                out = {"from": _at(day, 6), "likely": _at(day, 14), "to": _at(day, 22), "conf": 0.55,
                       "say": f"{amount_to_hindi_words(n, rupaye=False)} तारीख को"}
    if out is None and _has(s, _NEXT_WEEK):
        monday = today + timedelta(days=7 - today.weekday())
        out = {"from": _at(monday, 6), "likely": _at(monday + timedelta(days=2), 14), "to": _at(monday + timedelta(days=6), 22),
               "conf": 0.3, "say": "अगले हफ्ते"}
    if out is None:
        for i, t in enumerate(toks):
            if t in _DAYS:
                nums = _number_before(toks, i)
                if nums:
                    lo, hi = (nums[0], nums[-1]) if len(nums) == 2 else (nums[0], nums[0])
                    lo, hi = max(int(lo), 0), max(int(round(hi + 0.49)), int(lo))
                    if lo > HORIZON_DAYS:
                        return {"beyond": True, "conf": 0.2, "raw": text, "say": ""}
                    if lo == hi:
                        out = {"from": _at(today + timedelta(days=lo), 6), "likely": _at(today + timedelta(days=lo), 14),
                               "to": _at(today + timedelta(days=lo), 22), "conf": 0.45,
                               "say": f"{amount_to_hindi_words(lo, rupaye=False)} दिन में"}
                    else:
                        out = {"from": _at(today + timedelta(days=lo), 6), "likely": _at(today + timedelta(days=lo), 18),
                               "to": _at(today + timedelta(days=hi), 22), "conf": 0.45 if hi - lo <= 1 else 0.4,
                               "say": f"{amount_to_hindi_words(lo, rupaye=False)}-{amount_to_hindi_words(hi, rupaye=False)} दिन में"}
                    break
    if out is None and _has(s, _WEEK):
        out = {"from": _at(today + timedelta(days=5), 6), "likely": _at(today + timedelta(days=7), 14),
               "to": _at(today + timedelta(days=8), 22), "conf": 0.3, "say": "हफ्ते भर में"}
    if out is None:
        for wd, words in enumerate(_WEEKDAYS):
            if _has(s, words):
                ahead = (wd - today.weekday()) % 7 or 7
                day = today + timedelta(days=ahead)
                out = {"from": _at(day, 6), "likely": _at(day, 14), "to": _at(day, 22), "conf": 0.5, "say": f"{_WEEKDAY_HI[wd]} को"}
                break
    if out is None:
        for words, ahead, conf, said in _DAY_WORDS:
            i = _first(s, words)
            if i < 0:
                continue
            if ahead >= 1 and _has(s[i:], PAST) and not _has(s, _words("होगी|होगा|हो जाएगी|हो जायेगी|जाएगी|hogi|hoga|jayegi")):
                return {"past": True, "conf": 0.3, "raw": text}          # "कल खाली हुई थी": probably taken again
            day = today + timedelta(days=ahead)
            part = next((p for p in _PART if _has(s, p[0])), None)
            if part:
                _, a, b, c, name = part
                out = {"from": _at(day, a), "likely": _at(day, b), "to": _at(day, c), "conf": conf,
                       "say": f"{said} {name}" if said != "आज" or name != "रात" else "आज रात"}
            elif ahead == 0:
                late = now.hour >= 18
                out = {"from": now + timedelta(hours=1), "likely": _at(day, 18) if not late else now + timedelta(hours=3),
                       "to": _at(day, 22) if not late else _at(day + timedelta(days=1), 10), "conf": conf, "say": "आज"}
            else:
                out = {"from": _at(day, 6), "likely": _at(day, 14), "to": _at(day, 22), "conf": conf, "say": said}
            break
    if out is None and _has(s, _HOURS):
        out = {"from": now + timedelta(hours=1), "likely": now + timedelta(hours=2), "to": now + timedelta(hours=4),
               "conf": 0.7, "say": "थोड़ी देर में"}
    if out is None and _has(s, _SOON):
        out = {"from": now + timedelta(hours=2), "likely": now + timedelta(days=1), "to": now + timedelta(days=2),
               "conf": 0.3, "say": "जल्दी"}
    if out is None:
        return None
    if out["from"] < now:                                    # "आज सुबह" said in the afternoon: from now on
        out["from"] = now
    out["likely"] = min(max(out["likely"], out["from"]), out["to"])
    if _has(s, _TAK):                                        # "परसों तक": most likely near the end
        out["likely"] = out["to"] - (out["to"] - out["from"]) * 0.25
        out["say"] = out["say"] + (" तक" if not out["say"].endswith(("में", "को")) else "")
    if _has(s, _MAYBE):
        out["conf"] = round(out["conf"] - 0.15, 2)
    if _has(s, _SURE):
        out["conf"] = round(out["conf"] + 0.1, 2)
    out["conf"] = max(0.05, min(out["conf"], 0.95))
    out["raw"] = text
    if (out["from"] - now).days > HORIZON_DAYS:
        return {"beyond": True, "conf": 0.2, "raw": text, "say": ""}
    return out


# ------------------------------------------------------------------ one reply -> the facts in it
def read(text: str, now: datetime | None = None, asked: str = "") -> dict:
    """Everything one reply names. asked: the question it answers ("where" / "when" / "return"), so a bare "जयपुर" or
    "हाँ" means something. Empty values are left out."""
    s = f" {' '.join(tokens(text))} "
    got: dict = {}
    st = status_of(text)
    if st != "unknown":
        got["status"] = st
    t = towns(text)
    for k, slot in (("from", "trip_from"), ("to", "trip_to"), ("free", "free_city"), ("now", "now_city"), ("region", "region")):
        if t[k]:
            got[slot] = t[k]
    if t["loose"] and asked == "where":                      # "जयपुर" alone, as the answer to where
        got.setdefault("_loose", t["loose"])
    if t["loose"] and asked == "return":
        got["return_to"] = t["loose"][0]
    w = when(text, now)
    back = _has(s, CALL_BACK)
    if w and back and not w.get("unknown"):
        got["callback"] = w                                  # "दो दिन बाद फोन करना": a time to call, not a free time
    elif w:
        got["when"] = w
    if _has(s, RETURN) or asked == "return":
        no = _has(s, NO) and not _has(s, _words("कोई दिक्कत नहीं|koi dikkat nahi|प्रॉब्लम नहीं"))
        if no and _has(s, RETURN + YES) and _has(s, _words("चाहिए|chahiye|mil jaye|दिला दो")) and not _has(s, _words("नहीं चाहिए|nahi chahiye")):
            no = False
        yes = _has(s, YES) or _has(s, RETURN) and not no
        if no:
            got["wants_return"] = "no"
        elif yes:
            got["wants_return"] = "yes"
        if asked != "return" and t["loose"] and _has(s, RETURN):
            got["return_to"] = t["loose"][-1]
    if _has(s, STOP):
        got["stop"] = True
    return got


# ------------------------------------------------------------------ the questions on the call
STOP_INTENTS = {"busy", "dont_call", "human", "wrong_number", "unreachable"}


class FreeTalk:
    """The questions after "गाड़ी खाली नहीं है". hear(text) -> (what the agent says, the call ends now?)."""

    MAX_QUESTIONS = 3

    def __init__(self, lines: dict, now: datetime | None = None):
        self.V = lines
        self.now = (now or datetime.now(IST)).astimezone(IST)
        self.s: dict = {"status": "unknown", "now_city": "", "trip_from": "", "trip_to": "", "free_city": "", "region": "",
                        "when": None, "when_unknown": False, "wants_return": "unknown", "return_to": "", "callback": None,
                        "beyond": False, "past": False}
        self.free_said = False                   # the empty town was named by him (not taken from where the trip goes)
        self.asked: list[str] = []
        self.open = ""                           # the question waiting for his answer
        self.last_q = ""
        self.blank = 0                           # answers that added nothing
        self.words: list[str] = []
        self.stopped = ""
        self.acks = 0
        self.where_free = False                  # the open where-question asked where it will be empty
        self.asked_city = ""                     # the town named in the open question ("सूरत में कब तक खाली होगी?")

    # -------------------------------------------------- what he said
    def _merge(self, got: dict) -> bool:
        s, added = self.s, False
        st = got.get("status")
        if st and (s["status"] in ("unknown", "free_later") or st in ("inactive", "booked_elsewhere")) and st != s["status"]:
            s["status"], added = st, True
        for slot in ("trip_from", "trip_to", "now_city", "region", "return_to"):
            v = got.get(slot)
            if v and (not s[slot] or self.open in ("where", "return")) and s[slot] != v:
                s[slot], added = v, True
        if (self.open == "where" and self.where_free and got.get("now_city") and not got.get("free_city")
                and not s["free_city"]):
            got = {**got, "free_city": got["now_city"]}          # "किस शहर में खाली होगी?" - "पानीपत में"
        if got.get("free_city") and s["free_city"] != got["free_city"]:
            s["free_city"], self.free_said, added = got["free_city"], True, True
        loose = got.get("_loose") or []
        if loose:                                                # a bare town as the answer to "where"
            if s["status"] in ("repair", "no_driver") and not s["now_city"]:
                s["now_city"], added = loose[0], True
            elif s["status"] == "unloading_wait" and not s["free_city"]:
                s["free_city"] = s["now_city"] = loose[0]
                self.free_said, added = True, True
            elif len(loose) >= 2 and not s["trip_to"]:
                s["trip_from"], s["trip_to"], added = loose[0], loose[-1], True
            elif not s["trip_to"] and not s["free_city"]:
                s["trip_to"], added = loose[0], True
        w = got.get("when")
        if w:
            if w.get("unknown"):
                if self.open in ("when", ""):                    # "पता नहीं" answers the question that is open
                    added = added or not s["when_unknown"]
                    s["when_unknown"] = True
            elif w.get("beyond"):
                s["beyond"], added = True, True
            elif w.get("past"):
                s["past"], added = True, True
            elif s["when"] is None or self.open == "when":
                s["when"], added = w, True
                if self.open == "when" and self.asked_city and self.asked_city == self.free_city():
                    self.free_said = True                        # "सूरत में कब तक खाली?" - "परसों": Surat is his too
        if got.get("callback") and not s["callback"]:
            s["callback"], added = got["callback"], True
        if got.get("wants_return") and s["wants_return"] != got["wants_return"]:
            s["wants_return"], added = got["wants_return"], True
        return added

    def _where_known(self) -> bool:
        s = self.s
        if s["status"] in ("repair", "no_driver"):
            return bool(s["now_city"] or s["free_city"])
        return bool(s["free_city"] or s["trip_to"] or (s["status"] == "unloading_wait" and s["now_city"]))

    def free_city(self) -> str:
        """Where the truck will be empty: said, else where it is (repair, no driver, unloading), else where the trip ends."""
        s = self.s
        if s["free_city"]:
            return s["free_city"]
        if s["status"] in ("repair", "no_driver", "unloading_wait"):
            return s["now_city"]
        return s["trip_to"] or ("" if s["status"] in ("loading",) else s["now_city"] if s["status"] == "unknown" else "")

    # -------------------------------------------------- what to ask
    def _next(self) -> str:
        s = self.s
        if not self._where_known() and "where" not in self.asked:
            return "where"
        if s["when"] is None and not s["when_unknown"] and "when" not in self.asked:
            return "when"
        if s["wants_return"] == "unknown" and "return" not in self.asked and s["status"] not in ("repair", "no_driver"):
            return "return"
        return ""

    def _ack(self) -> str:
        opts = [a for a in self.V["free_ack"].split("|") if a]
        self.acks += 1
        return opts[(self.acks - 1) % len(opts)]

    def _question(self, q: str) -> str:
        s, V = self.s, self.V
        city = self.free_city()
        hi = places.name_hi(city) if city else ""
        self.asked_city = city if q == "when" and hi and s["status"] not in ("repair", "no_driver", "booked_elsewhere") else ""
        if q == "where":
            key = {"repair": "free_q_where_now", "no_driver": "free_q_where_now", "unloading_wait": "free_q_unload_city",
                   "on_trip": "free_q_route", "loading": "free_q_route"}.get(s["status"], "free_q_where_free")
            self.where_free = key == "free_q_where_free"
            return V[key]
        if q == "when":
            if s["status"] == "repair":
                return V["free_q_when_repair"]
            if s["status"] == "no_driver":
                return V["free_q_when_driver"]
            if s["status"] == "booked_elsewhere":
                return V["free_q_when_booked"]
            return V["free_q_when_city"].format(city=hi) if hi else V["free_q_when"]
        return V["free_q_return_city"].format(city=hi) if hi else V["free_q_return"]

    def _close(self) -> str:
        s, V = self.s, self.V
        if self.stopped == "busy":
            return V["end_busy"]
        if s["status"] == "inactive":
            return V["free_close_inactive"]
        city = self.free_city()
        hi = places.name_hi(city) if city and places.place(city) and places.place(city)["kind"] == "city" else ""
        w = s["when"]
        say = w["say"] if w and not s["beyond"] else ""
        verb = V["free_verb_ready"] if s["status"] in ("repair", "no_driver") else V["free_verb_free"]
        if not say and not hi:
            return V["end_not_free"]
        where = f"{hi} में " if hi else ""
        when_ = f"{say} " if say else ""
        return V["free_close"].format(what=f"{when_}{where}{verb}".strip())

    def hear(self, text: str, intent: str | None = None) -> tuple[str, bool]:
        """His reply (the first one is the "not free" itself). Returns (the line to say, end the call after it)."""
        if intent == "repeat" and self.last_q:
            return self.last_q, False
        self.words.append(text)
        got = read(text, self.now, self.open)
        if got.get("stop") or intent in STOP_INTENTS:
            self.stopped = "busy"
            self._merge(got)
            return self._close(), True
        added = self._merge(got)
        if self.open and not added:
            self.blank += 1
        s = self.s
        if s["status"] == "inactive" or s["beyond"] or self.blank >= 2 or len(self.asked) >= self.MAX_QUESTIONS:
            return self._close(), True
        q = self._next()
        if not q:
            return self._close(), True
        self.asked.append(q)
        self.open = q
        self.last_q = self._question(q)
        return f"{self._ack()} {self.last_q}", False

    def silent(self) -> tuple[str, bool]:
        """He said nothing: the question once more; the second time, close with what was noted."""
        if self.last_q and not getattr(self, "_reasked", False):
            self._reasked = True
            return self.last_q, False
        return self._close(), True

    # -------------------------------------------------- what is kept
    def result(self) -> dict:
        s = self.s
        w = s["when"] if s["when"] and not s["beyond"] else None
        city = self.free_city()
        conf = w["conf"] if w else 0.0
        if w and not self.free_said:
            conf *= 0.8                                          # the empty town was worked out, not said
        level = "medium" if w and city and self.free_said else "low"
        iso = lambda d: d.isoformat() if d else None
        cb = s["callback"]
        return {"status": s["status"] if s["status"] != "unknown" else ("free_later" if w else "unknown"),
                "now_city": s["now_city"], "trip_from": s["trip_from"], "trip_to": s["trip_to"],
                "free_city": city, "free_city_said": self.free_said, "region": s["region"],
                "free_from": iso(w["from"]) if w else None, "free_likely": iso(w["likely"]) if w else None,
                "free_to": iso(w["to"]) if w else None, "when_say": w["say"] if w else "",
                "when_unknown": s["when_unknown"], "beyond": s["beyond"], "past": s["past"],
                "confidence": round(conf, 2), "conf_level": level,
                "wants_return": s["wants_return"], "return_to": s["return_to"],
                "callback_at": iso(cb["likely"]) if cb and cb.get("likely") else None,
                "owner_words": " | ".join(self.words)[:1000], "questions": len(self.asked), "stopped": self.stopped,
                "at": self.now.isoformat()}
