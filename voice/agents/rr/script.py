"""RR agent: what it SAYS on a phone call. Only the lines where it differs from the TezzMax agent are listed here.

Every key that is not listed is said as the TezzMax agent says it (voice/agents/tezzmax/script.py). To change what the
RR agent says, add or edit a line here; to see all the keys, open the TezzMax script. Lines are spoken Hindi written for a
female voice (the voice's gender is applied for you). The first starting point is the TezzMax lines with the agent's name
changed: "Rolling Radius" (RR) instead of "Tez Setu". Change them to the wording you want.
"""
# The RR agent's job: phone a driver whose booking is confirmed, as the RR transporter, and ask where he is now.
CHECKIN = {
    "checkin_open": "नमस्ते जी, मैं रोलिंग रेडियस ट्रांसपोर्टर से बोल रही हूँ। {origin} से {dest} की आपकी गाड़ी की बुकिंग कन्फ़र्म है। "
                    "आप अभी कहाँ पर हैं? गाँव या हाईवे का नाम बता दीजिए।",
    "checkin_ask_again": "माफ़ कीजिए, जगह समझ नहीं आई। आप किस गाँव, शहर या हाईवे के पास हैं?",
    "checkin_ask_landmark": "कोई पास का बड़ा शहर, टोल या ढाबे का नाम बता दीजिए।",
    "checkin_thanks": "ठीक है, धन्यवाद। आपकी लोकेशन नोट कर ली है। सुरक्षित चलिए।",
    "checkin_give_up": "ठीक है सर, हम आपको थोड़ी देर में फिर कॉल करेंगे। धन्यवाद।",
}

OVERRIDES = {
    **CHECKIN,
    "carrier_offer": 'नमस्ते जी, मैं रोलिंग रेडियस से बोल रही हूँ। {by}{origin} से {dest} का लोड है, {weight} टन, {date} को लोडिंग। भाड़ा {price}। कन्फ़र्म कीजिए।',
    "book_open": 'नमस्ते जी, मैं रोलिंग रेडियस की ट्रक बुकिंग असिस्टेंट हूँ। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो रही है। उससे पहले कुछ शर्तें बतानी हैं। ध्यान से सुन लीजिए।',
    "book_open_plain": 'नमस्ते जी, मैं रोलिंग रेडियस की ट्रक बुकिंग असिस्टेंट हूँ। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो रही है।',
    "book_open_listen": 'नमस्ते जी, मैं रोलिंग रेडियस की ट्रक बुकिंग असिस्टेंट हूँ। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो रही है। इसके लिए {n} शर्तें और सावधानियाँ हैं। क्या आप बुकिंग से पहले इन्हें सुनना चाहेंगे? हाँ या नहीं बोलिए।',
    "book_open_listen_one": 'नमस्ते जी, मैं रोलिंग रेडियस की ट्रक बुकिंग असिस्टेंट हूँ। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो रही है। इसके लिए एक शर्त है। क्या आप बुकिंग से पहले इसे सुनना चाहेंगे? हाँ या नहीं बोलिए।',
    "q_who": 'जी, मैं रोलिंग रेडियस की ट्रक बुकिंग असिस्टेंट हूँ। {by}{origin} से {dest} का लोड है, भाड़ा {price}। {open_q}',
    "q_machine": 'जी, मैं रोलिंग रेडियस की ट्रक बुकिंग असिस्टेंट हूँ। {by}{origin} से {dest} का लोड है, भाड़ा {price}। {open_q}',
}
