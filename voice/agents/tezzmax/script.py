"""TezzMax agent: everything it SAYS on a phone call (spoken Hindi, written for a female voice).

Edit a line here to change what this agent says. Keys not listed here fall back to the Hinglish chat lines.
The RR agent (voice/agents/rr/script.py) lists only the lines where it differs from this one.
"""
# Phone calls: spoken Hindi in Devanagari for the voice (Indic Parler / indic-tiny). Prices, numbers, cities and
# dates are turned into words by hindi.spoken_facts, so "₹48,500" is said "अड़तालीस हज़ार पाँच सौ रुपये".
# Short sentences: a phone line is harder to follow than a chat. Further details: our agent calls the owner back.
VOICE = {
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
    "pay_berger": "पेमेंट अस्सी प्रतिशत एडवांस, और बीस प्रतिशत पीओडी और डैमेज रिपोर्ट मिलने के दस से पंद्रह दिन बाद होगा।",
    "q_payment_berger": "पेमेंट अस्सी प्रतिशत एडवांस, और बीस प्रतिशत पीओडी और डैमेज रिपोर्ट मिलने के दस से पंद्रह दिन बाद होगा। {open_q}",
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
    "book_open": "नमस्ते जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो गई है। इसकी कुछ शर्तें बतानी हैं। ध्यान से सुन लीजिए।",
    "book_open_plain": "नमस्ते जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो गई है।",
    "book_open_listen": "नमस्ते जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो गई है। इसके लिए {n} शर्तें और सावधानियाँ हैं। क्या आप ये शर्तें सुनना चाहेंगे? हाँ या नहीं बोलिए।",
    "book_open_listen_one": "नमस्ते जी, मैं तेज़ सेतु हूँ, आपकी ट्रक बुकिंग असिस्टेंट। {by}{origin} से {dest}, {date} की लोडिंग के लिए आपकी बुकिंग कन्फ़र्म हो गई है। इसके लिए एक शर्त है। क्या आप ये शर्त सुनना चाहेंगे? हाँ या नहीं बोलिए।",
    "book_listen_q": "क्या आप ये शर्तें और सावधानियाँ सुनना चाहेंगे? हाँ या नहीं बोलिए।",
    "book_listen_again": "माफ़ कीजिए, साफ़ सुनाई नहीं दिया। क्या आप शर्तें सुनना चाहेंगे? हाँ या नहीं बोलिए।",
    "book_skip": "ठीक है जी। बुकिंग पक्की कर दें? हाँ या नहीं बोलिए।",
    "book_ok": "ठीक है?",
    "book_final": "क्या आप ये सभी शर्तें मानते हैं? बुकिंग पक्की कर दें? हाँ या नहीं बोलिए।",
    "book_final_plain": "बुकिंग पक्की कर दें? हाँ या नहीं बोलिए।",
    "book_done": "धन्यवाद जी, आपकी बुकिंग पक्की हो गई। आगे की जानकारी हमारा एजेंट देगा।",
    "book_declined": "ठीक है जी, हमारा एजेंट आपसे बात करेगा। धन्यवाद।",
    # Second call: the owner has talked to our agent and has his number, so he is asked to call him again.
    "book_tell": "शर्तों की पुष्टि या किसी और जानकारी के लिए आप हमारे एजेंट को दोबारा कॉल कर सकते हैं।",
    "book_unrelated": "ये सवाल इस बुकिंग से जुड़ा नहीं है।",
    "book_continue_q": "क्या मैं आगे की शर्तें बताऊँ? हाँ या नहीं बोलिए।",
    "book_next": "चलिए, आगे बढ़ते हैं।|अब आगे की बात:|और एक बात ये है कि|अब अगली शर्त:",   # said in turn after an answer
    "book_rate_told": "आपकी बुकिंग उसी रकम पर कन्फ़र्म हुई है, जो आपने हमारे एजेंट से तय की थी।",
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
    # The truck is not free now: 2-3 short questions (truckmatch/free_words.py), then one line saying back what was noted.
    "free_ack": "अच्छा जी।|ठीक है।|समझ गई।|हाँ जी।",
    "free_q_route": "गाड़ी कहाँ से कहाँ जा रही है?",
    "free_q_where_free": "गाड़ी किस शहर में खाली होगी?",
    "free_q_unload_city": "किस शहर में अनलोड हो रही है?",
    "free_q_where_now": "गाड़ी अभी किस शहर में है?",
    "free_q_when": "कब तक खाली हो जाएगी?",
    "free_q_when_city": "{city} में कब तक खाली हो जाएगी?",
    "free_q_when_repair": "कब तक ठीक हो जाएगी?",
    "free_q_when_driver": "ड्राइवर कब तक आ जाएगा?",
    "free_q_when_booked": "उसके बाद गाड़ी कब तक खाली होगी?",
    "free_q_return": "वहाँ से वापसी का माल चाहिए क्या?",
    "free_q_return_city": "{city} से वापसी का माल चाहिए क्या?",
    "free_verb_free": "खाली होगी",
    "free_verb_ready": "तैयार होगी",
    "free_close": "ठीक है जी, गाड़ी {what}, नोट कर लिया। माल होगा तो हम आपको कॉल करेंगे। धन्यवाद।",
    "free_close_inactive": "ठीक है जी, जानकारी के लिए धन्यवाद।",
    # Fallback steps when the reply was not understood (no apology, a narrower question each time).
    "nu_choice": "{price} में कन्फ़र्म कीजिए। हाँ या नहीं बोलिए।",
    "nu_give_up": "ठीक है सर, हमारा एजेंट आपको कॉल करके पूरी बात बताएगा। धन्यवाद।",
    "repeat_give_up": "लगता है आवाज़ साफ़ नहीं आ रही। मैं थोड़ी देर में फिर कॉल करती हूँ। धन्यवाद।",
    # His reply came through as no words: say so, then the last line again.
    "unheard": "माफ़ कीजिए, आपकी बात सुनाई नहीं दी। मैंने कहा था:",
    "resume": "जी, तो सुनिए:",
    "noisy_call_back": "लगता है आपके आस-पास काफ़ी शोर है, बात साफ़ सुनाई नहीं दे रही। हम थोड़ी देर में फिर कॉल करेंगे। धन्यवाद।",
    "voice_are_you_there": "हैलो, क्या आप मुझे सुन पा रहे हैं?",
    "voice_bye_silent": "लगता है आवाज़ नहीं आ रही। मैं बाद में फिर कॉल करती हूँ। धन्यवाद।",
    "voice_callback": "ठीक है, मैं पार्टी से बात करके आपको वापस बताती हूँ। धन्यवाद।",
}
