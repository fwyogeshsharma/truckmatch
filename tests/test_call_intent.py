"""Owner questions on a phone call (truckmatch/owner_queries.py). Add every new real phrase from the call logs."""
from truckmatch.owner_queries import call_intent

CASES = {
    # the call itself (call 20261219-77e51e)
    "repeat": ["सुनाई नहीं दे रहा", "हैलो", "हैलो हैलो हैलो", "क्या बोला", "फिर से बोलो", "आवाज़ नहीं आ रही",
               "sunai nahi de raha", "hello hello", "बोलो", "आवाज़ कट रही है"],
    "stop": ["रुक जा", "रुको", "ek minute"],
    # questions about the load: answered from the load record
    "more": ["और बताओ", "पहले बताओ", "पूरा बताओ", "aur batao"],
    "route": ["कहाँ की गाड़ी है", "कहा का लोड है", "किधर का लोड है", "कहाँ से कहाँ", "कहाँ से", "kidhar ka load hai", "लोडिंग कहाँ से है"],
    "weight": ["कितने टंड", "कितना टन है", "कितना टन चाहिए", "kitna ton", "वज़न कितना है", "हाँ कितना टन है"],
    "truck_size": ["कितने टन का ट्रक चाहिए", "कितने टन की गाड़ी चाहिए", "kitne ton ka truck chahiye",
                   "कितना टन ट्रक चाहिए", "और कितने टर्न ड्रग चाहिए", "कितने टन ट्रक चाहिए कितने टन ट्रक चाहिए"],
    "truck": ["कौन सा ट्रक चाहिए", "कौन सी गाड़ी चाहिए", "kaun sa truck chahiye", "कितने चक्के की गाड़ी"],
    "material": ["माल क्या है", "क्या लोड है", "maal kya hai"],
    "date": ["लोडिंग कब है", "किस दिन लगानी है", "loading kab hai"],
    "rate": ["भाड़ा कितना है", "रेट क्या है", "कितना दोगे", "rate kya hai"],
    "payment": ["एडवांस कितना मिलेगा", "पेमेंट कब मिलेगा", "advance kitna"],
    "commission": ["कमीशन कितना कटेगा", "दलाली कितनी", "commission kitna"],
    "other_detail": ["हॉल्टिंग मिलेगा क्या", "टोल किसका", "बिल्टी कौन बनाएगा"],
    "who": ["कौन बोल रहा है", "आप कौन", "किस कंपनी से", "कौन", "kaun bol raha hai"],
    "number_source": ["नंबर कहाँ से मिला", "number kahan se mila"],
    "purpose": ["मतलब", "क्या काम है", "समझ नहीं आया"],
    "machine": ["मशीन बोल रही है क्या", "रिकॉर्डिंग है क्या", "robot hai kya"],
    # these end the call
    "busy": ["अभी गाड़ी चला रहा हूँ बाद में कॉल करना", "अभी बिज़ी हूँ", "baad mein call karo", "टाइम नहीं है"],
    "wrong_number": ["गलत नंबर है", "wrong number", "मेरी गाड़ी नहीं है"],
    "dont_call": ["दोबारा फोन मत करना", "call mat karo"],
    "human": ["किसी आदमी से बात कराओ", "एजेंट से बात कराओ"],
}

# Normal replies to the offer: these must go to the price rules untouched.
REPLIES = ["हाँ चलेगा", "नहीं", "नहीं चाहिए", "सत्तर हज़ार लगेगा", "हैलो, सत्तर हज़ार लगेगा", "theek hai", "हाँ पक्का",
           "बहत्तर हज़ार से कम नहीं होगा", "रेट ठीक है", "रेट कम है", "भाड़ा बढ़ाओ", "गाड़ी खाली नहीं है", "ठीक है",
           "हा चले गया", "कितना टन है, सत्तर हज़ार लगेगा", ""]


def test_owner_queries():
    for intent, phrases in CASES.items():
        for t in phrases:
            assert call_intent(t) == intent, f"{t!r}: expected {intent}, got {call_intent(t)}"


def test_real_replies_are_not_queries():
    for t in REPLIES:
        assert call_intent(t) is None, f"{t!r}: got {call_intent(t)}"


def test_which_truck_is_not_who_is_calling():
    """Call 20261221-f38b07: these got "मैं तेज़ सेतु से बोल रहा हूँ" instead of the truck."""
    want = {"ट्रक कौन सा चाहिए": "truck", "फॉटर कौन सा चाहिए": "truck", "gaadi kaun si chahiye": "truck",
            "ट्रक कौन सा चाहिए इसमें कितने टाइम ट्रक चाहिए": "truck_size", "कौन सा माल है": "material",
            "हाँ चलेगा पर कितने प्राइस पे लेकर जाना है": "rate",
            "कौन": "who", "कौन बोल रहा है": "who", "कौन सी कंपनी से हो": "who", "हाँ चलेगा": None}
    assert {t: call_intent(t) for t in want} == want
