"""What the owner said on a phone call, besides yes / no / a price: picked out by key words.

    call_intent("कितना टन है")  -> "weight"        call_intent("हाँ चलेगा") -> None (a normal reply: negotiate)

The voice agent answers each of these from a fixed line filled from the load record, then asks the open question
again ("चलेगा?"). Nothing here decides a price. Design and sources: docs/owner-query-findings.md.
The phrase lists are a starting list (no published Hindi load-call transcripts exist): grow them from the call logs,
and add every new phrase to tests/test_call_intent.py.
"""
import re

from .hindi import amounts, normalize
from .llm import _B, _has, _word_re, classify_reply, is_walkaway

# ---------------------------------------------------------------- the call itself
# Didn't hear: say the offer again. ("सुनाई नहीं" holds a नहीं that is not a no.)
REPEAT_STRONG = ["sunai nahi", "sunai nhi", "sunayi nahi", "sunaai nahi", "awaz nahi", "awaaz nahi", "aawaz nahi",
                 "awaz kat", "awaaz kat", "network nahi", "kya bola", "kya bole", "kya kaha", "kya bol rahe",
                 "phir se", "fir se", "dobara bol", "dobara bata", "ek baar aur", "repeat", "zor se", "jor se",
                 "सुनाई नहीं", "सुनायी नहीं", "आवाज नहीं", "आवाज कट", "नेटवर्क नहीं", "क्या बोला", "क्या बोले",
                 "क्या कहा", "क्या बोल रहे", "फिर से", "दोबारा बोल", "दोबारा बता", "एक बार और", "जोर से"]
# Only when nothing else was said: a bare "हैलो" / "बोलो" after our line means he did not catch it.
REPEAT_WEAK = ["hello", "helo", "halo", "bolo", "boliye", "haan bolo", "batao", "bataiye",
               "हैलो", "हेलो", "हलो", "बोलो", "बोलिए", "बोलिये", "हाँ बोलो", "बताओ", "बताइए", "बताइये"]
# Wait, let me speak: "जी, बोलिए" and listen.
STOP = ["ruk ja", "ruk jao", "ruko", "rukiye", "ek minute", "ek second", "ek min", "hold karo",
        "रुक जा", "रुक जाओ", "रुको", "रुकिए", "रुकिये", "एक मिनट", "एक सेकंड", "होल्ड करो"]

# ---------------------------------------------------------------- these end the call politely
DONT_CALL = ["phone mat", "call mat", "fone mat", "tang mat", "pareshan mat",
             "फोन मत", "कॉल मत", "तंग मत", "परेशान मत"]
WRONG_NUMBER = ["wrong number", "galat number", "galat nambar", "gaadi nahi hai", "gadi nahi hai", "truck nahi hai",
                "meri gaadi nahi", "रॉन्ग नंबर", "रांग नंबर", "गलत नंबर", "गाडी नहीं है", "ट्रक नहीं है",
                "मेरी गाडी नहीं", "मेरा ट्रक नहीं"]
HUMAN = ["aadmi se baat", "insaan se baat", "insan se baat", "agent se baat", "kisi se baat kara", "sir se baat",
         "agent ko call", "agent ko bol", "agent se call", "call karwao", "call karvao", "call karao",
         "आदमी से बात", "इंसान से बात", "एजेंट से बात", "किसी से बात करा", "सर से बात",
         "एजेंट को कॉल", "एजेंट को बोल", "एजेंट से कॉल", "कॉल करवाओ", "कॉल कराओ", "कॉल करवाइए"]
BUSY = ["busy", "gaadi chala", "gadi chala", "driving", "baad mein", "baad me", "baadme", "time nahi", "shaam ko",
        "kal call", "kal phone", "phir call", "fir call", "later",
        "बिजी", "व्यस्त", "गाडी चला", "बाद में", "टाइम नहीं", "शाम को", "कल कॉल", "कल फोन", "फिर कॉल"]

# ---------------------------------------------------------------- questions about the load (answer, then ask again)
MACHINE = ["machine", "recording", "robot", "computer", "मशीन", "रिकॉर्डिंग", "रोबोट", "कंप्यूटर"]
NUMBER_SOURCE = ["number kahan se", "number kaha se", "number kisne", "number kaise mila", "number kis ne",
                 "नंबर कहाँ से", "नंबर कहां से", "नंबर किसने", "नंबर कैसे मिला"]
TRUCK = ["kaun sa truck", "kaunsa truck", "kaun si gaadi", "kaunsi gaadi", "kaun si gadi", "kaisi gaadi",
         "kitne chakke", "chakka", "tyre", "tayar", "foot", "feet", "container", "open body", "trailer", "taurus",
         "कौन सा ट्रक", "कौनसा ट्रक", "कौन सी गाडी", "कौनसी गाडी", "कैसी गाडी", "कितने चक्के", "चक्का", "चक्के",
         "टायर", "फुट", "फीट", "कंटेनर", "ओपन बॉडी", "ट्रेलर", "टोरस"]
# The company the load is for is not named on a call: "our agent will tell you" (the goods are said).
COMPANY = ["kis company", "kaun si company", "konsi company", "kaunsi company", "company", "firm", "party",
           "किस कंपनी", "कौन सी कंपनी", "कौनसी कंपनी", "कंपनी", "कम्पनी", "फर्म", "पार्टी"]
WHO = ["kaun bol", "kon bol", "aap kaun", "aap kon", "kaun ho", "kaun hai", "kahan se bol", "kaha se bol",
       "कौन बोल", "आप कौन", "कौन हो", "कौन है", "कहाँ से बोल", "कहां से बोल"]
PURPOSE = ["kya confirm", "क्या कन्फर्म", "क्या कंफर्म", "matlab", "kya kaam", "kis liye", "kisliye", "kyon phone", "kyu phone", "samajh nahi", "samjha nahi",
           "samjhi nahi", "मतलब", "क्या काम", "किस लिए", "किसलिए", "क्यों फोन", "समझ नहीं", "समझा नहीं", "समझी नहीं"]
NOT_FOLLOWED = ["samajh nahi", "samjha nahi", "samjhi nahi", "समझ नहीं", "समझा नहीं", "समझी नहीं"]
PAYMENT = ["advance", "balance", "payment", "cash", "paisa kab", "paise kab", "paisa kaise", "paise kaise",
           "एडवांस", "बैलेंस", "पेमेंट", "कैश", "पैसा कब", "पैसे कब", "पैसा कैसे", "पैसे कैसे"]
COMMISSION = ["commission", "kamishan", "dalali", "katoge", "katega", "kaatoge",
              "कमीशन", "दलाली", "काटोगे", "कटेगा"]
OTHER_DETAIL = ["halting", "detention", "toll", "hamali", "bilty", "bilti", "party kaun", "kanta", "diesel",
                "unloading", "हॉल्टिंग", "हाल्टिंग", "डिटेंशन", "टोल", "हमाली", "बिल्टी", "पार्टी कौन", "कांटा",
                "डीजल", "अनलोडिंग",
                "munshiyana", "munsiyana", "munshi", "मुंशियाना", "मुंशी", "मुंसी"]       # a company may say "no munshiyana"
# "टर्न", "टंड", "ड्रग": how the ears wrote "टन" and "ट्रक" on call 20261219-14:29 ("और कितने टर्न ड्रग चाहिए").
TONNE = ["ton", "tonne", "tan", "टन", "टर्न", "टंड", "टन्न", "कितने टाइम ट्रक", "कितने टाइम का ट्रक"]
VEHICLE = ["truck", "trak", "gaadi", "gadi", "ट्रक", "गाडी", "गाड़ी", "ड्रग", "ट्रग", "टरक"]
WEIGHT = ["ton", "tonne", "wajan", "vajan", "wazan", "kitna maal", "kitna mal", "overload",
          "टन", "टर्न", "टंड", "वजन", "कितना माल", "ओवरलोड"]
MATERIAL = ["kaun sa maal", "konsa maal", "कौन सा माल", "कौनसा माल", "maal kya", "mal kya", "kya maal", "kya mal", "material", "kya saman", "saman kya",
            "माल क्या", "क्या माल", "मटेरियल", "क्या सामान", "सामान क्या",
            "kis cheez ka", "kis chij ka", "load mein kya", "load me kya", "maal mein kya",
            "किस चीज का", "किस चीज़ का", "लोड में क्या", "माल में क्या", "गाडी में क्या",
            "maal batao", "mal batao", "pehle maal", "pahle maal", "maal ka naam", "माल बताओ", "माल बताइए",
            "पहले माल", "माल का नाम"]
# "लोड" for the goods themselves. Checked after RATE: "लोड का कितना दोगे" / "कितने का लोड है" ask for the money.
LOAD_WEIGHT = ["load kitna", "kitna load", "load kitni", "maal kitna", "mal kitna", "how much load", "how much is the load",
               "how heavy", "लोड कितना", "कितना लोड", "लोड कितनी", "माल कितना", "लोट कितना", "कितना लोट"]
LOAD_WHAT = ["load kya", "kya load", "load hai kya", "kaun sa load", "kaunsa load", "konsa load", "load kaun sa",
             "load kaunsa", "kaisa load", "load kaisa", "what is the load", "what load", "which load",
             "लोड क्या", "क्या लोड", "लोड है क्या", "कौन सा लोड", "कौनसा लोड", "लोड कौन सा", "लोड कौनसा", "कैसा लोड",
             "लोड कैसा", "व्हाट इज द", "वॉट इज द",
             "लोट क्या", "क्या लोट", "कौन सा लोट", "लोट कौन सा"]        # "लोट": how the ears wrote "लोड" at 8 kHz
HOW_MUCH = ["how much", "हाउ मच", "हाव मच"]                          # with "load": the weight, not the money
LOAD_WORD = ["load", "लोड", "लोट"]
DATE = ["kab", "kis din", "kaun se din", "tarikh", "tareekh", "date",
        "कब", "किस दिन", "कौन से दिन", "तारीख", "डेट"]
ROUTE = ["kidhar", "kahan se", "kaha se", "kahan ka", "kaha ka", "kahan jana", "kaha jana", "kahan tak",
         "kahan ke liye", "kahan ki", "kaha ki", "kahan ke", "loading kahan", "khali kahan", "route",
         "किधर", "कहाँ से", "कहां से", "कहाँ का", "कहां का", "कहाँ जाना", "कहां जाना", "कहाँ तक", "कहां तक",
         "कहाँ के लिए", "कहां के लिए", "कहाँ की", "कहां की", "कहा की", "कहा का", "कहा से", "कहाँ के", "कहां के", "लोडिंग कहाँ", "लोडिंग कहां", "खाली कहाँ", "खाली कहां", "रूट"]
RATE = ["bhada", "bhara", "bhaada", "rate", "kiraya", "kitna doge", "kitne doge", "kitna milega", "kitne ka",
        "kitna paisa", "paisa kitna", "kitne mein", "price", "प्राइस", "प्राइज", "कितने पैसे",
        "भाडा", "रेट", "किराया", "कितना दोगे", "कितने दोगे", "कितना मिलेगा", "कितने का", "कितना पैसा",
        "पैसा कितना", "कितने में"]
MORE = ["aur batao", "aur bataiye", "aage bolo", "aage batao", "pura batao", "poora batao", "pehle batao",
        "pahle batao", "detail", "jankari", "ke baare mein", "ke bare me",
        "और बताओ", "और बताइए", "आगे बोलो", "आगे बताओ", "पूरा बताओ", "पहले बताओ", "डिटेल", "जानकारी", "के बारे में"]
WHO_WEAK = ["kaun", "kon", "कौन"]
# "कौन सा / सी" = "which one", never "who". Call 20261221-f38b07: "ट्रक कौन सा चाहिए" got the "who is calling" answer.
WHICH = ["kaun sa", "kaunsa", "kon sa", "konsa", "kaun si", "kaunsi", "konsi",
         "कौन सा", "कौनसा", "कौन सी", "कौनसी", "कौन से", "कौनसे"]
WHICH_WANTED = [f"{w} {c}" for w in WHICH for c in ("chahiye", "chaiye", "चाहिए", "चाहिये")]

# A question word: with one of these a "हाँ ... कितना टन है" is a question, not a yes.
QWORD = ["kya", "kitna", "kitne", "kitni", "kab", "kahan", "kaha", "kidhar", "kaun", "kaise", "kaisi",
         "क्या", "कितना", "कितने", "कितनी", "कब", "कहाँ", "कहां", "किधर", "कौन", "कैसे", "कैसी"]

# Checked in this order: the first list with a hit names the question.
QUESTIONS = [("number_source", NUMBER_SOURCE), ("truck", TRUCK), ("company", COMPANY), ("who", WHO), ("purpose", PURPOSE),
             ("payment", PAYMENT), ("commission", COMMISSION), ("other_detail", OTHER_DETAIL), ("weight", WEIGHT),
             ("material", MATERIAL), ("date", DATE), ("route", ROUTE), ("rate", RATE),
             ("weight", LOAD_WEIGHT), ("load", LOAD_WHAT), ("more", MORE),
             ("who", WHO_WEAK)]
# The phone company's recording, not the owner. Call 20261221-19c584: "कृपया कुछ समय पश्चात प्रयास करे ... नंबर यू हेव डाल"
UNREACHABLE = ["samay pashchat", "pashchat prayas", "number you have", "number you are", "not reachable", "subscriber",
               "समय पश्चात", "समय पश्चात्", "पश्चात प्रयास", "पुनः प्रयास", "नंबर यू", "नॉट रीचेबल", "सब्सक्राइबर",
               "कवरेज क्षेत्र", "नंबर पर आप कॉल", "आपके द्वारा डायल", "डायल किया गया"]
# The truck is not free now: on a trip, loaded, or free only later. Ends the call: "हम फिर कभी कॉल करेंगे".
NOT_FREE = ["khali hogi", "khali hoga", "khali ho jayegi", "khali ho jaegi", "khali ho jayega", "kal khali", "free hogi",
            "free hoga", "free ho jayegi", "gaadi load hai", "gadi load hai", "gaadi bhari", "gadi bhari", "chal rahi hai",
            "trip pe", "trip par", "raste mein hai", "parso", "parson", "do din baad", "teen din baad", "agle hafte",
            "next week",
            "खाली होगी", "खाली होगा", "खाली हो जाएगी", "खाली हो जायेगी", "खाली हो जाएगा", "कल खाली", "फ्री होगी",
            "फ्री होगा", "फ्री हो जाएगी", "गाडी लोड है", "गाडी भरी", "चल रही है", "ट्रिप पर", "ट्रिप पे",
            "रास्ते में है", "परसों", "दो दिन बाद", "तीन दिन बाद", "अगले हफ्ते", "अगले सप्ताह", "नेक्स्ट वीक",
            # the truck is busy / in the garage / has no driver: the call goes on with 2-3 short questions (free_words.py)
            "khali nahi", "khali nahin", "free nahi", "lagi hui", "lagi hai", "maal bhara", "loading chal", "unloading",
            "line me khadi", "garage me", "workshop me", "driver nahi", "driver chhutti", "doosri party", "dusri party",
            "खाली नहीं", "खाली नही", "फ्री नहीं", "लगी हुई", "लगी है", "माल भरा", "भरी हुई", "लोडिंग चल", "लोडिंग पे", "लोडिंग में",
            "अनलोडिंग", "लाइन में खड़ी", "गैराज में", "वर्कशॉप में", "ड्राइवर नहीं", "ड्राइवर छुट्टी", "दूसरी पार्टी", "बुक हो गई",
            "बेच दी", "driver ghar", "ड्राइवर घर", "ड्राइवर गांव", "ड्राइवर भाग",
            "hafte bhar", "ek hafta", "हफ्ते भर", "हफ्तेभर", "एक हफ्ता", "एक हफ्ते"]
# "5 तारीख को खाली होगी": the figure is a date, not a price
NOT_FREE_DATE = ["tarikh", "tareekh", "din baad", "din me", "din mein", "तारीख", "तारिख", "दिन बाद", "दिन में"]
ENDS_CALL = {"dont_call", "wrong_number", "human", "busy", "unreachable", "not_free"}


def _hit(low: str, raw: str, words: list[str]) -> bool:
    # raw as well: normalize() turns "रु" (rupee) into a space, which breaks words like "रुको"
    return _has(low, words) or any(_word_re(w, False).search(raw) for w in words)


def call_intent(text: str) -> str | None:
    """The owner's query, or None when it is a normal reply to the offer (yes / no / a price / unknown).

    'repeat' 'stop' | 'dont_call' 'wrong_number' 'human' 'busy' 'not_free' (these end the call) | 'machine' 'number_source'
    'truck' 'truck_size' 'who' 'purpose' 'payment' 'commission' 'other_detail' 'weight' 'material' 'load' 'date' 'route' 'rate' 'more'
    """
    low, raw = normalize(text).strip(), text.lower()
    if not low:
        return None
    if _hit(low, raw, UNREACHABLE):
        return "unreachable"
    if _hit(low, raw, DONT_CALL):
        return "dont_call"
    if _hit(low, raw, WRONG_NUMBER):
        return "wrong_number"
    if _hit(low, raw, REPEAT_STRONG):
        return "repeat"
    if _hit(low, raw, NOT_FOLLOWED):                      # "समझ नहीं आया": the नहीं here is not a no
        return "purpose"
    if _hit(low, raw, NOT_FREE) and _hit(low, raw, NOT_FREE_DATE) and not _hit(low, raw, QWORD):
        return "not_free"                                 # "5 तारीख को खाली होगी": 5 is a date, not ₹5,000
    if any(a["value"] >= 1000 and not a["negated"] for a in amounts(text)):
        return None                                       # he named a price: that is a reply, negotiate on it
    decision, _ = classify_reply(text)
    if _hit(low, raw, HUMAN):
        return "human"
    if _hit(low, raw, MACHINE):
        return "machine"
    if _hit(low, raw, NOT_FREE) and not _hit(low, raw, QWORD):
        return "not_free"                                 # "कल से गाड़ी खाली होगी": not now, call again sometime
    asks = decision == "unclear" or _hit(low, raw, QWORD)   # "रेट ठीक है" is a yes; "रेट क्या है" is a question
    if asks and decision != "counter":
        # "कितने टन का ट्रक चाहिए": the size of the TRUCK, not the weight of the load (call 20261219, 14:30)
        if _hit(low, raw, TONNE) and _hit(low, raw, VEHICLE):
            return "truck_size"
        if _hit(low, raw, HOW_MUCH) and _hit(low, raw, LOAD_WORD) and not _hit(low, raw, RATE):
            return "weight"
        which = _hit(low, raw, WHICH)
        if which and (_hit(low, raw, VEHICLE) or _hit(low, raw, WHICH_WANTED)):
            return "truck"                                # "ट्रक कौन सा चाहिए", "कौन सा चाहिए"
        for name, words in QUESTIONS:
            if which and words is WHO_WEAK:
                continue
            if _hit(low, raw, words):
                if decision == "reject" and (name == "rate" or is_walkaway(text)):
                    break                                 # "रेट नहीं जमा", "गाड़ी खाली नहीं": a no, not a question
                if name == "date" and _hit(low, raw, BUSY):
                    break                                 # "बाद में कब..." is about calling later
                return name
    if _hit(low, raw, BUSY):
        return "busy"
    if decision != "unclear":
        return None
    if _hit(low, raw, STOP):
        return "stop"
    if _hit(low, raw, REPEAT_WEAK):
        return "repeat"
    return None
