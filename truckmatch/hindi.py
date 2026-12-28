"""Hindi / Hinglish understanding helpers for owner replies.

Speech-to-text gives Hindi in two scripts - Roman ("adtalis hazaar") and
Devanagari ("अड़तालीस हज़ार") - with many spellings. This module:
  * normalizes both scripts (nukta, chandrabindu, Devanagari digits, commas);
  * reads spoken amounts: "sadhe adtalis hazaar" -> 48500, "dedh lakh" -> 150000,
    "ek lakh das hazaar" -> 110000, "48 हज़ार" -> 48000;
  * picks the amount the owner is asking for when there are several
    ("45 nahi chalega, 49 do" -> 49000) and skips tonnes, km and times.
"""
from __future__ import annotations

import re

# ------------------------------------------------------------ normalization
_DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_NUKTA = str.maketrans({"़": None, "ँ": "ं",            # nukta dropped, ँ -> ं
                        "क़": "क", "ख़": "ख", "ग़": "ग", "ज़": "ज",
                        "ड़": "ड", "ढ़": "ढ", "फ़": "फ", "य़": "य"})


def normalize(text: str) -> str:
    """Lowercase, unify Devanagari spellings and digits, drop thousands separators and ₹."""
    t = text.lower().translate(_DEV_DIGITS).translate(_NUKTA)
    t = re.sub(r"(?<=\d),(?=\d)", "", t)
    return t.replace("।", " ").replace("॥", " ").replace("₹", " ").replace("rs.", " ").replace("रु", " ")


TOKEN = re.compile(r"\d+(?:\.\d+)?|[a-z]+|[ऀ-ॿ]+")


def tokens(text: str) -> list[str]:
    return TOKEN.findall(normalize(text))


def _key(word: str) -> str:
    """Spelling-tolerant key: chaalees / chalis / chalees all become 'chalis'."""
    if re.match(r"[ऀ-ॿ]", word):
        return word.replace("ी", "ि").replace("ू", "ु")   # ी->ि, ू->ु
    w = word.replace("chh", "ch").replace("w", "v").replace("z", "j")
    w = w.replace("aa", "a").replace("ee", "i").replace("oo", "u")
    w = re.sub(r"(.)\1", r"\1", w)
    return re.sub(r"(?<=[aeiou])h$", "", w)                                      # gyarah -> gyara


# ------------------------------------------------------------ number words
# value: Roman spellings | Devanagari spellings
_NUMBERS = {
    1: "ek|एक", 2: "do|दो", 3: "teen tin|तीन", 4: "char chaar|चार", 5: "paanch panch|पांच",
    6: "chhe chhah che chha|छह छः छे छ", 7: "saat|सात", 8: "aath|आठ", 9: "nau|नौ", 10: "das|दस",
    11: "gyarah|ग्यारह", 12: "barah|बारह", 13: "terah|तेरह", 14: "chaudah|चौदह", 15: "pandrah|पंद्रह",
    16: "solah|सोलह", 17: "satrah|सत्रह", 18: "atharah|अठारह", 19: "unnees|उन्नीस", 20: "bees|बीस",
    21: "ikkees|इक्कीस", 22: "baees bais|बाईस", 23: "teis|तेईस", 24: "chaubees|चौबीस",
    25: "pachchees pachees|पच्चीस", 26: "chhabbees|छब्बीस", 27: "sattaees sattais|सत्ताईस",
    28: "atthaees athais|अट्ठाईस", 29: "untees|उनतीस", 30: "tees|तीस", 31: "iktees|इकतीस",
    32: "battees|बत्तीस", 33: "taintees tentis|तैंतीस", 34: "chauntees|चौंतीस", 35: "paintees pentis|पैंतीस",
    36: "chhattees|छत्तीस", 37: "saintees sentis|सैंतीस", 38: "adtees artees arthtis|अड़तीस",
    39: "untaalees|उनतालीस", 40: "chaalees|चालीस", 41: "iktaalees|इकतालीस", 42: "bayaalees|बयालीस",
    43: "taintaalees tentalis|तैंतालीस", 44: "chauvaalees chavalis|चौवालीस चवालीस",
    45: "paintaalees pentalis|पैंतालीस", 46: "chhiyaalees chiyalis|छियालीस", 47: "saintaalees sentalis|सैंतालीस",
    48: "adtaalees artaalees athtalis|अड़तालीस", 49: "unchaas|उनचास", 50: "pachaas|पचास",
    51: "ikyaavan ikyavan|इक्यावन", 52: "baavan|बावन", 53: "tirepan|तिरेपन", 54: "chauvan|चौवन",
    55: "pachpan|पचपन", 56: "chhappan|छप्पन", 57: "sattaavan|सत्तावन", 58: "atthaavan|अट्ठावन",
    59: "unsath|उनसठ", 60: "saath|साठ", 61: "iksath|इकसठ", 62: "baasath|बासठ", 63: "tirsath|तिरसठ",
    64: "chaunsath chausath|चौंसठ चौसठ", 65: "painsath paisath|पैंसठ पैसठ", 66: "chhiyaasath|छियासठ", 67: "sadsath|सड़सठ",
    68: "adsath|अड़सठ", 69: "unhattar|उनहत्तर", 70: "sattar|सत्तर", 71: "ikhattar|इकहत्तर",
    72: "bahattar|बहत्तर", 73: "tihattar|तिहत्तर", 74: "chauhattar|चौहत्तर", 75: "pachhattar|पचहत्तर",
    76: "chhihattar|छिहत्तर", 77: "sathattar|सतहत्तर", 78: "athhattar athattar|अठहत्तर अठत्तर", 79: "unyaasi unaasi unnasi|उन्यासी उनासी उन्नासी उनयासी",
    80: "assi|अस्सी", 81: "ikyaasi|इक्यासी", 82: "bayaasi|बयासी", 83: "tiraasi|तिरासी",
    84: "chauraasi|चौरासी", 85: "pachaasi|पचासी", 86: "chhiyaasi|छियासी", 87: "sattaasi|सत्तासी",
    88: "atthaasi|अट्ठासी", 89: "navaasi|नवासी", 90: "nabbe|नब्बे", 91: "ikyaanave|इक्यानवे",
    92: "baanave|बानवे", 93: "tiraanave|तिरानवे", 94: "chauraanave|चौरानवे", 95: "pachaanave|पचानवे",
    96: "chhiyaanave|छियानवे", 97: "sattaanave sataanave|सत्तानवे सतानवे सत्तान्वे", 98: "atthaanave|अट्ठानवे", 99: "ninyaanave|निन्यानवे",
    1.5: "dedh derh|डेढ़", 2.5: "dhai dhaai|ढाई",
}
NUMBER = {_key(normalize(w)): float(v) for v, spellings in _NUMBERS.items() for w in spellings.replace("|", " ").split()}
FRACTION = {_key(normalize(w)): v for w, v in
            [("saadhe", .5), ("sadhe", .5), ("sade", .5), ("साढ़े", .5), ("sava", .25), ("sawa", .25),
             ("सवा", .25), ("paune", -.25), ("pone", -.25), ("पौने", -.25)]}
MULT = {_key(normalize(w)): v for w, v in
        [("sau", 100), ("सौ", 100), ("hundred", 100), ("hazaar", 1e3), ("hazar", 1e3), ("hajar", 1e3),
         ("hajaar", 1e3), ("हज़ार", 1e3), ("thousand", 1e3), ("k", 1e3), ("lakh", 1e5), ("lac", 1e5),
         ("lakhs", 1e5), ("लाख", 1e5)]}
# Words that are also ordinary words ("saath" = with) - only numbers when a multiplier follows.
AMBIGUOUS = {_key("saath")}
UNITS = {_key(normalize(w)) for w in
         "ton tons tonne tonnes t mt km kms kilometer baje din ghante ghanta feet ft foot % percent tyre wheel "
         "pratishat pratisat parsent टन किलोमीटर बजे दिन घंटे फीट प्रतिशत परसेंट".split()}
NEG = {"nahi", "nahin", "nai", "na", "not", "नहीं", "नही", "ना"}
# Money that is not the freight price: "advance 30", "25000 advance", "toll 2000" (finding U6).
CONTEXT = {_key(normalize(w)) for w in
           "advance adv adwance toll diesel dijal kharcha kharch labour munshiana detention halting balance "
           "pod emi एडवांस एडवान्स टोल डीजल डीज़ल खर्चा खर्च लेबर हॉल्टिंग बैलेंस".split()}
AND = {"aur", "and", "और"}
# "रुपये" after a figure (normalize() turns "रु" into a space, leaving "पये"/"पए").
CURRENCY = {"पये", "पए", "पया", "रूपए", "रूपये", "रूपया", "rupaye", "rupaiye", "rupay", "rupees", "rupee",
            "rupiya", "rupya", "rs", "inr"}
SE = {"se", "से"}


def _num(tok: str) -> float | None:
    if re.fullmatch(r"\d+(?:\.\d+)?", tok):
        return float(tok)
    return NUMBER.get(_key(tok))


def amounts(text: str) -> list[dict]:
    """All money amounts in the text, in order: [{'value', 'start', 'end'}] (end = token index after it)."""
    toks, out, i = tokens(text), [], 0
    while i < len(toks):
        start, total, cur, frac, words, mult, after_sau = i, 0.0, None, 0.0, 0, False, False
        while i < len(toks):
            k, n = _key(toks[i]), _num(toks[i])
            if k in FRACTION and cur is None:
                frac = FRACTION[k]
            elif n is not None and cur is None:
                cur, words = n + frac, words + 1
                frac, single = 0.0, toks[i]
            elif n is not None and after_sau and n < 100:
                cur += n                                 # "सात सौ पचास" = 750
                after_sau = False
            elif k in MULT:
                m = MULT[k]
                if m == 100:
                    cur = (cur if cur is not None else 1) * 100
                    after_sau = True
                else:
                    total += (cur if cur is not None else 1 + frac) * m
                    cur, frac = None, 0.0
                mult = True
            else:
                break
            i += 1
        if i == start:
            i += 1
            continue
        value = total + (cur or 0)
        if i < len(toks) and _key(toks[i]) in UNITS:
            continue                                     # "18 ton", "10 baje"
        if not mult:
            if words != 1:
                continue
            if not single[0].isdigit() and (_key(single) in AMBIGUOUS or not 20 <= value < 100):
                continue                                 # "do", "ek", "saath" alone are not prices
            if value < 500:                              # "85" / "adtalis" in a freight talk = thousands
                value *= 1000
        if value >= 1000 and value % 1000 == 0 and not after_sau:
            extra, j = _hundreds(toks, i)                # "44 5 hundred", "48 500", "47 aur 500" (finding U8)
            if extra:
                value, i = value + extra, j
        if value >= 1000:
            near = toks[max(start - 1, 0):start] + toks[i:i + 2]
            out.append({"value": value, "start": start, "end": i, "negated": _negated(toks, i),
                        "context": any(_key(t) in CONTEXT for t in near)})
    return out


def _hundreds(toks: list[str], j: int) -> tuple[float, int]:
    """Hundreds said after a thousands figure: '500', '5 hundred', 'paanch sau', optionally after 'aur'."""
    if j < len(toks) and toks[j] in AND:
        j += 1
    if j >= len(toks):
        return 0, j
    n = _num(toks[j])
    if n is None:
        return 0, j
    if toks[j].isdigit() and 100 <= n <= 999:
        return n, j + 1
    if 1 <= n <= 9 and j + 1 < len(toks) and MULT.get(_key(toks[j + 1])) == 100:
        k, value = j + 2, n * 100
        if k < len(toks) and (m := _num(toks[k])) is not None and m < 100:
            value, k = value + m, k + 1                  # "saat sau pachaas"
        return value, k
    return 0, j


def _negated(toks: list[str], end: int) -> bool:
    """'45 nahi chalega' and 'haan 45 mein toh kabhi nahi' refuse 45; '48 se kam nahi' asks 48 (floor);
    '45 chalega na' (tag question) and '50 do, nahi to rehne do' do not refuse (findings U5, U1)."""
    while end < len(toks) and toks[end] in CURRENCY:
        end += 1                                         # "55 hazaar rupaye se kam nahi"
    after = toks[end:end + 4]
    if not after or after[0] in SE:
        return False
    for j, t in enumerate(after):
        if t.isdigit():                                  # next figure starts: stop looking
            break
        if t in NEG:
            nxt = after[j + 1] if j + 1 < len(after) else None
            if nxt in ("to", "toh", "तो"):
                return False
            if t in ("na", "ना") and end + j == len(toks) - 1:
                return False                             # sentence-final "na" is a tag, not a "no"
            return True
    return False


def ask_amount(text: str) -> tuple[float | None, bool]:
    """The amount being asked for, and whether amounts were mentioned only to be refused."""
    found = amounts(text)
    if not found:
        return None, False
    kept = [a for a in found if not a["negated"] and not a["context"]]
    if not kept:
        return None, any(a["negated"] for a in found)
    return kept[-1]["value"], False


# ------------------------------------------------------------ "sounds unfinished" (turn-taking)
# Words a sentence rarely ends on: the owner is probably mid-thought ("aur…", "lekin…", "देखो भाई…").
_CONTINUE = {_key(normalize(w)) for w in
             "aur and or ya se to toh ki ke ka lekin magar par but matlab jaise kyunki kyonki agar "
             "और या से तो कि के का लेकिन मगर पर मतलब जैसे क्योंकि अगर".split()}
_FILLER = {_key(normalize(w)) for w in "dekho dekhiye suno suniye umm um uh aa haan-to देखो देखिए सुनो सुनिए".split()}


def sounds_unfinished(text: str) -> bool:
    """True when the owner probably paused mid-sentence, so the agent should wait a little longer.

    Turn-taking test (16 Dec 2026): owners pause mid-number ("अड़तालीस… हज़ार पाँच सौ", "एक लाख… बीस हज़ार").
    Holds after: a bare number 11–99 ("अड़तालीस", "48"), "lakh" ("एक लाख"), a fraction word ("साढ़े"),
    a joining word ("aur", "lekin", "से") or a filler in the last two words ("देखो भाई").
    Never holds after "हज़ार"/"sau" endings, yes/no words or complete sentences.
    """
    toks = tokens(text)
    if not toks:
        return False
    last, k = toks[-1], _key(toks[-1])
    if k in FRACTION or k in _CONTINUE:
        return True
    if MULT.get(k) == 1e5:                                   # "एक लाख…" usually goes on: "…बीस हज़ार"
        prev = toks[-2] if len(toks) > 1 else ""
        pn = _num(prev)
        if _key(prev) in FRACTION or (pn is not None and not float(pn).is_integer()):
            return False                                     # "डेढ़ लाख", "सवा लाख", "ढाई लाख" are complete prices
        return True
    n = _num(last)
    if n is not None and k not in AMBIGUOUS and k not in MULT:
        if last.isdigit():
            return 10 <= n < 100                             # "48…" (not "48000", not "500")
        return 11 <= n < 100                                 # "अड़तालीस…" (not "do", "ek", "teen")
    return any(_key(t) in _FILLER for t in toks[-2:])


# ------------------------------------------------------------ amount -> spoken Hindi (for text-to-speech)
_SPOKEN = {}
for _v, _spellings in _NUMBERS.items():
    if float(_v).is_integer():
        _SPOKEN[int(_v)] = _spellings.split("|")[1].split()[0]      # first Devanagari spelling
_SPOKEN[5] = "पाँच"
_SPOKEN[48] = "अड़तालीस"


def amount_to_hindi_words(amount: float, rupaye: bool = True) -> str:
    """48500 -> 'अड़तालीस हज़ार पाँच सौ रुपये'. Spelled out in full (no sadhe/sava) so it cannot be misheard.

    Text-to-speech engines misread digits and commas ("ninety-two comma zero zero zero"), so the agent
    always speaks prices through this function. Supports 1 .. 99,99,999 rupees (rounded to whole rupees).
    """
    n = int(round(amount))
    if not 0 < n < 10_000_000:
        raise ValueError(f"amount out of range for speech: {amount}")
    parts = []
    for unit, word in ((100_000, "लाख"), (1_000, "हज़ार"), (100, "सौ")):
        q, n = divmod(n, unit)
        if q:
            parts.append(f"{_SPOKEN[q]} {word}")
    if n:
        parts.append(_SPOKEN[n])
    return " ".join(parts) + (" रुपये" if rupaye else "")


# ------------------------------------------------------------ facts -> spoken Hindi (voice calls)
CITY_HI = {
    "pune": "पुणे", "mumbai": "मुंबई", "chennai": "चेन्नई", "delhi": "दिल्ली", "new delhi": "नई दिल्ली",
    "bangalore": "बैंगलोर", "bengaluru": "बेंगलुरु", "hyderabad": "हैदराबाद", "kolkata": "कोलकाता",
    "ahmedabad": "अहमदाबाद", "surat": "सूरत", "jaipur": "जयपुर", "lucknow": "लखनऊ", "kanpur": "कानपुर",
    "nagpur": "नागपुर", "indore": "इंदौर", "bhopal": "भोपाल", "nashik": "नासिक", "aurangabad": "औरंगाबाद",
    "ludhiana": "लुधियाना", "amritsar": "अमृतसर", "chandigarh": "चंडीगढ़", "gurgaon": "गुड़गांव",
    "gurugram": "गुरुग्राम", "noida": "नोएडा", "ghaziabad": "गाज़ियाबाद", "agra": "आगरा", "varanasi": "वाराणसी",
    "patna": "पटना", "ranchi": "रांची", "raipur": "रायपुर", "vadodara": "वडोदरा", "rajkot": "राजकोट",
    "coimbatore": "कोयंबटूर", "madurai": "मदुरै", "kochi": "कोच्चि", "vizag": "वाइज़ैग",
    "visakhapatnam": "विशाखापत्तनम", "vijayawada": "विजयवाड़ा", "guwahati": "गुवाहाटी",
    "bhubaneswar": "भुवनेश्वर", "goa": "गोवा", "kolhapur": "कोल्हापुर", "sandila": "संडीला",
    "hosur": "होसुर", "bhiwandi": "भिवंडी", "panipat": "पानीपत", "meerut": "मेरठ", "jodhpur": "जोधपुर",
    "udaipur": "उदयपुर", "kota": "कोटा", "jamshedpur": "जमशेदपुर", "dhanbad": "धनबाद", "allahabad": "इलाहाबाद",
    "prayagraj": "प्रयागराज", "gorakhpur": "गोरखपुर", "bareilly": "बरेली", "dehradun": "देहरादून",
}
MONTH_HI = ["जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून", "जुलाई", "अगस्त", "सितंबर", "अक्टूबर",
            "नवंबर", "दिसंबर"]
_MONTH_EN = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]


TRUCK_HI = {"container": "कंटेनर", "open_body": "ओपन बॉडी", "trailer": "ट्रेलर", "tanker": "टैंकर",
            "tipper": "टिपर", "reefer": "रीफ़र", "lcv": "छोटी"}


MATERIAL_HI = {
    "paper rolls": "पेपर रोल", "paper": "पेपर", "tiles": "टाइल्स", "pharma cartons": "दवाई के कार्टन", "pharma": "दवाई",
    "medicines": "दवाई", "cables": "केबल", "plastic granules": "प्लास्टिक दाने", "plastic": "प्लास्टिक",
    "auto parts": "ऑटो पार्ट्स", "machinery": "मशीनरी", "yarn bales": "धागे की गांठों", "yarn": "धागे", "steel": "स्टील", "paint and putty": "पेंट और पुट्टी", "paint": "पेंट", "paints": "पेंट",
    "iron": "लोहे", "cement": "सीमेंट", "cotton": "कॉटन", "textiles": "कपड़े", "textile": "कपड़े", "garments": "कपड़े",
    "rice": "चावल", "wheat": "गेहूँ", "sugar": "चीनी", "onion": "प्याज", "vegetables": "सब्ज़ी", "fruits": "फल",
    "furniture": "फ़र्नीचर", "electronics": "इलेक्ट्रॉनिक्स", "chemicals": "केमिकल", "fmcg": "किराने", "grain": "अनाज",
    "solar structure": "सोलर स्ट्रक्चर", "solar structures": "सोलर स्ट्रक्चर", "solar panel": "सोलर पैनल",
    "solar panels": "सोलर पैनल", "wire": "वायर", "wires": "वायर",
    "marble": "मार्बल", "coal": "कोयले", "sand": "रेत", "fertilizer": "खाद", "wood": "लकड़ी", "timber": "लकड़ी",
}


def spoken_facts(facts: dict) -> dict:
    """Make template facts speakable by a Hindi voice: prices and numbers in words, cities and dates in
    Devanagari. Unknown cities stay as written (the voice reads simple Roman words reasonably)."""
    out = dict(facts)
    for k in ("price", "ask", "fee", "fair", "low", "high", "ceiling"):
        if isinstance(out.get(k), (int, float)):
            out[k] = amount_to_hindi_words(out[k])
    for k in ("origin", "dest"):
        if isinstance(out.get(k), str):
            out[k] = CITY_HI.get(out[k].strip().lower(), out[k])
    if isinstance(out.get("truck"), str):
        out["truck"] = TRUCK_HI.get(out["truck"].strip().lower(), out["truck"])
    if isinstance(out.get("material"), str):
        out["material"] = MATERIAL_HI.get(" ".join(out["material"].lower().split()), out["material"])
    if isinstance(out.get("days"), (int, float)) and out["days"] >= 1:
        out["days"] = amount_to_hindi_words(out["days"], rupaye=False)
    sz = out.get("size")                    # "25 ton" / "25 ton, 12 wheel" / "20 feet" -> "पच्चीस टन, बारह चक्के" ...
    if isinstance(sz, str):
        words = []
        for part in sz.split(","):
            m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(ton|wheel|feet)\s*", part.lower())
            if not m:
                words = []
                break
            n = float(m.group(1))
            words.append((amount_to_hindi_words(n, rupaye=False) if n.is_integer() else m.group(1)) + " " +
                         {"ton": "टन", "wheel": "चक्के", "feet": "फ़ुट"}[m.group(2)])
        if words:
            out["size"] = " और ".join(words)
    w = out.get("weight")
    if isinstance(w, (int, float)):
        out["weight"] = amount_to_hindi_words(w, rupaye=False) if float(w).is_integer() else str(w)
    d = out.get("date")
    if isinstance(d, str):                                   # "17 Dec" -> "सत्रह दिसंबर"
        parts = d.split()
        if len(parts) == 2 and parts[0].isdigit() and parts[1][:3].lower() in _MONTH_EN:
            out["date"] = (amount_to_hindi_words(int(parts[0]), rupaye=False) + " "
                           + MONTH_HI[_MONTH_EN.index(parts[1][:3].lower())])
    return out
