# End-to-end test report (29 Dec 2026)

What was tested, what passed, what failed, and what was fixed. Phone numbers are masked.

## 1. Code tests

285 passed, 1 skipped (`tests/test_db.py`: needs the PostgreSQL driver, which only the Mac has).

After pulling Aman's 5 commits (companies, truck size, second call, PostgreSQL), 11 old tests no longer matched and were updated:
6 chat tests written before companies, and 5 call tests that expected the old first call (the truck-size question now comes first).

## 2. Chat, end to end (real app over its WebSocket, real Qwen on the Mac, every write in a temp folder)

**Passed:** company question; truck size per company (Berger tons / wheels, Raydean feet, Bajrang Wire tons) and wrong sizes refused;
step-by-step; form; changes after posting ("12 nahi 14 ton", "date 2/1 kar do"); price question gives the market rate; a second load in
the same chat refused; call / call all / call &lt;number&gt; / call stop; 30 ton alert in the chat; book &lt;number&gt;; clear and delete.

**Fixed during the test:**
- A load was never marked booked after a call. Now: each call's result is shown (T1, T2 ...), a summary of the best ones comes when all
  calls are done, a first-call yes is noted (not booked), "confirmed T2" / "make second call" / "book all" sends the terms call, and the
  first owner to accept the terms books the load. Saved and restored after a restart.
- Many more ways to ask: "call", "call above", "sabko call karo", "call again", "call T2 again", "T1, T3 booked", "second call to T3".
- The user's route rate is read in every common form and is the price on the call: the call starts 5% below it (nearest ₹10); an owner
  who is not agreeing is asked his price; up to the rate is taken; above it he is told "up to the rate, not more".
- No company charge amounts on calls; payment and terms stay on the second call; the first-call yes says "हाँ नोट कर ली है".
- "price 42000 kar do" was read as ₹42,000,000 ("k" of "kar"); "rate 42000" was saved as a 4-star feedback.
- The call queue is now saved per user (logs/call_queue) and comes back after a restart; "call stop" stops only that user's calls.

**Still open:**
- A company or size in the first message is ignored ("... paint tomorrow berger 25 ton" still asks the company).
- "Truck type not given" is repeated after every reply, even for companies that take only open body.
- The Raydean size question says "(ton)" but lists feet.
- The form accepts 25 ton + 6 wheel and silently keeps only 25 ton.
- Company questions in the chat (halting, labour, payment) get a vague Qwen answer (no rates in chat is intended).

## 3. Simulated calls (scripted owner voice, 8 kHz phone line, real ears / brain / voice, real Qwen)

50 calls: 19 scenarios with no noise and with loud noise (road rumble + horn + crowd), 6 key scenarios with light hiss and road rumble.
The owner's voice is the tiny TTS, not a real person, so ears accuracy here is a rough guide only.

| Noise | Ears heard the owner exactly |
|---|---|
| none | 49 / 64 turns (77%) |
| light | 14 / 24 (58%) |
| road | 15 / 24 (62%) |
| loud | 35 / 62 (56%) |

(Some "misses" are two scripted lines merged into one turn, or हूँ / हूं spelling.)

**Passed with no noise:** yes, hello-hello, can't hear, questions, 30 ton (field alert raised), counter at a fixed price, busy (call back
later), not free (the right closing line), who / company / payment questions, silence (three tries, then "we'll call later"), interrupt,
goods unknown (asked twice: a person calls), all five second-call scenarios (all yes, no midway, repeat, unclear twice, Raydean).

**Failed / to fix:**
1. **Owner states his truck size** ("नौ टन की गाड़ी है", "पच्चीस टन बारह चक्का") and it is taken as a question: the agent tells the size it
   needs and does not check his. A wrong truck is not refused (c05), a right one is asked again (c01). His reply is also missing from the trace.
2. **Wrong number misheard** as "गर्त नंबर" was not understood: the wrong-number words need the common mishearings.
3. **Truck not free** ends with the right line but is recorded as a plain "no"; it should be "call again later".
4. **Noise: whole sentences heard as nothing.** With road or loud noise, the ears returned empty text for several turns (questions,
   "तीस टन की गाड़ी है", "नहीं, ये नहीं होगा"). Results: c04 / c11 ended "a person calls", b02 ended as no answer, and under loud noise
   the 30 ton truck was not noticed (no field alert). This is the biggest problem for real calls from the road.
5. Under noise "हाँ ठीक है" was sometimes heard "तो ठीक है", "लोडिंग" as "रोडिंग", "हाल्टिंग" as "हार्टिंग".

Traces: `logs/calls/2026-12-29/e2e-*` (trace.md, audio, call.wav).

## 4. Real phone test

Not done yet: needs a person on a second phone acting as the owner, in a quiet room and then with a TV / traffic noise.

## 5. Next

Fix the call bugs 1-3 and the chat items; look into empty turns under noise (4) with real recorded noise; then the real phone test.
