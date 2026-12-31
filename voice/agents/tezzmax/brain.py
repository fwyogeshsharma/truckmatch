"""TezzMaxBrain, the TezzMax agent's brain: the owner's words -> Coordinator (rules + ML limits) -> what the agent says next.

Also runs the call itself: opening line, "are you there?" after silence, hanging up when the deal is booked
or closed, and the call log (one JSON file per call in logs/calls/<date>/, no database).
"""
import asyncio
import re
import time

from loguru import logger
from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, CancelFrame, EndFrame, Frame,
                                   InterruptionFrame, StartFrame, TranscriptionFrame, TTSSpeakFrame,
                                   EndWorkerFrame)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from truckmatch import companies
from truckmatch.agents import Coordinator
from truckmatch.free_words import FreeTalk
from truckmatch.mixed import pieces
from truckmatch.llm import T, classify_reply, is_walkaway, yes_and_no
from truckmatch.owner_queries import ENDS_CALL, call_intent
from voice import call_settings as cfg
from voice.agent.barge import meant_for_agent
from voice.agent.frames import OwnerSpeechFrame, QuietSpeechFrame
from voice.agent.trace import CallTrace


def _no_ji(line: str) -> str:
    """A line said again after "जी, तो सुनिए:" / "मैंने कहा था:": without its own leading "जी," ("जी, तो सुनिए: जी, ...")."""
    return line[4:] if line.startswith("जी, ") else line


class TezzMaxBrain(FrameProcessor):
    V = T["voice"]                            # the lines it speaks; each call sets its agent's own (see __init__)

    def __init__(self, co: Coordinator, truck_id: str, log: CallTrace, **kw):
        super().__init__(**kw)
        self.co, self.truck_id, self.log = co, truck_id, log
        self.V = co.llm.voice                 # the lines this agent speaks (voice/agents/<agent>/script.py)
        self.phone = co.trucks[truck_id].phone
        self.reprompts = 0
        self.ending = False
        self._silence: asyncio.Task | None = None
        self._max: asyncio.Task | None = None
        self.saved = None
        self.opening: list[str] = []          # the opening offer, said again if the owner didn't hear it
        # Three separate counters (docs/owner-query-findings.md): owner asked to repeat / we did not understand /
        # owner silent. Each has its own steps; all go back to 0 when a reply is understood.
        self.repeats = 0
        self.not_understood = 0
        self.quiet_asks: list[float] = []     # times we asked "please repeat" after a quiet (background) voice
        self.agent_talking = False
        self.goods_asked = 0                  # asked what the goods are while the load record has none
        self.last_reply = ""                  # the Coordinator's last line: tells which question is open
        self._warm: asyncio.Task | None = None
        self._last_text = ""                 # what the owner said last (labour questions are told apart by it)
        self.big_truck = 0                    # a flagged truck size (30 ton) the owner named
        self.call_result = None               # how the call ended, when it was not a booking / plain no
        # The second call ("book <number>"): the company's terms are read in parts, each part answered, then a final yes.
        self.second = getattr(co, "second_call", None)       # {"company", "groups"} or None (the first call)
        # -1 = "do you want to listen to the terms?"; 0.. = the part whose question is open; len(groups) = the final yes
        self.part = -1 if self.second and self.second["groups"] else 0
        self.unclear = 0
        self.resume_ask = False                                   # second call: "shall I go on with the terms?" is open
        self.nexts = 0                                            # which "on to the next term" words were said last
        self.accepted = False
        # The first call: before a yes or a price is taken, the owner says he has the truck wanted (size and type).
        self.truck_ok = self.second is not None               # the second call is a booking: that was settled
        self.truck_wait = False                               # the question is open
        self.truck_held = ""                                  # his yes / price, taken once the truck is confirmed
        self.truck_asks = 0
        # "गाड़ी खाली नहीं है": 2-3 short questions (where, when free, return load), kept for "trucks free soon near X"
        self.free: FreeTalk | None = None
        self.last_line = ""                       # the agent's last line (not the "not heard" / silence lines)
        self.unheard = 0                          # replies in a row we could not be sure of (said "not heard" for)
        self.resumes = 0                          # the agent was cut off by talk not meant for it: cut line said again
        self.doubts = 0                           # "सुनाई नहीं दी" said this call (all reasons): too many = a noisy place

    # ------------------------------------------------------------------ helpers
    def _thread(self):
        load_id = self.co.truck_busy.get(self.truck_id)
        deal = self.co.deals.get(load_id) if load_id else None
        return deal, (deal.threads.get(self.truck_id) if deal else None)

    def _drain_mine(self) -> list[str]:
        mine = [m for m in self.co.outbox if m.role == "carrier" and m.to == self.phone]
        self.co.outbox = [m for m in self.co.outbox if m not in mine]
        return [m.text for m in mine]

    async def _say(self, text: str, why: str = ""):
        if not why.startswith(("unheard", "quiet voice", "silence", "resume")):
            self.last_line = text                 # said again, word for word, when his reply was not heard
        self.log.agent_line(text, why)
        logger.info(f"AGENT: {text}")
        await self.push_frame(TTSSpeakFrame(text=text))

    async def _quiet_voice(self):
        """A voice much quieter than the owner's was ignored: it may have been him, far from the phone. Ask him to
        repeat, but only now and then, so people talking around him do not make the agent keep asking."""
        now = time.monotonic()
        if (self.ending or self.agent_talking or len(self.quiet_asks) >= cfg.QUIET_ASK_REPEAT_MAX
                or (self.quiet_asks and now - self.quiet_asks[-1] < cfg.QUIET_ASK_REPEAT_GAP_SECS)):
            self.log.add("system", "quiet background voice ignored")
            return
        self.quiet_asks.append(now)
        self._cancel_timer()
        await self._say(self.V["quiet_repeat"], "quiet voice ignored: asked the owner to repeat")

    async def _hang_up(self, reason: str):
        if self.ending:
            return
        self.ending = True
        self._cancel_timer()
        self.log.add("system", f"hang up: {reason}")
        # Ask the pipeline task to end: it sends EndFrame from the start, so queued speech still plays out first.
        await self.push_frame(EndWorkerFrame(), FrameDirection.UPSTREAM)

    def _cancel_timer(self):
        if self._silence:
            self._silence.cancel()
            self._silence = None

    async def _silence_timer(self):
        await asyncio.sleep(cfg.SILENCE_REPROMPT_SECS)
        if self.ending:
            return
        self.reprompts += 1
        if self.free is not None:                       # the not-free questions: asked once more, then the closing line
            line, end = self.free.silent()
            await self._say(line, "silence: the not-free question again" if not end else "silence: not-free answers noted")
            if end:
                await self._hang_up(self.call_result or "owner silent")
            return
        if self.reprompts == 1 and self.second:
            await self._say(self._part_line(), "silence 1: the open part again")
        elif self.reprompts == 1 and self.truck_wait:
            await self._say(self._truck_question(), "silence 1: the truck question again")
        elif self.reprompts == 1 and self._thread()[1] is not None:
            # First silence: he may simply have missed the question. Say it again, short.
            await self._say(self._line("voice_repeat_short"), "silence 1: short offer again")
        elif self.reprompts <= 1 + cfg.SILENCE_REPROMPTS:
            await self._say(self.V["voice_are_you_there"], "silence 2: are you there")
        else:
            self.call_result = "no_answer_retry"
            await self._say(self.V["voice_bye_silent"], "silence 3: call back later")
            await self._hang_up("owner silent")

    async def _max_timer(self):
        await asyncio.sleep(cfg.MAX_CALL_SECS)
        await self._say(self.V["voice_callback"], "max call length")
        await self._hang_up("max call length")

    def _part_line(self) -> str:
        """The open question of the second call: the next part of the terms, or the final yes."""
        groups = self.second["groups"]
        if self.part < 0:
            return self.V["book_listen_q"]
        if self.part < len(groups):
            return f"{groups[self.part]} {self.V['book_ok']}"
        return self.V["book_final" if groups else "book_final_plain"]

    async def _second_owner(self, text: str):
        """Owner's reply on the second call. Only a clear yes goes on; nothing here says a price or changes a term."""
        intent = call_intent(text) if text.strip() else None
        decision = classify_reply(text)[0] if text.strip() else "empty"
        resume, self.resume_ask = self.resume_ask, False          # "shall I go on?" counts for this reply only
        if intent in ENDS_CALL:                                   # busy / wrong number / wants a person ...
            await self._answer(intent)
        elif intent == "stop":
            await self._say(self.V["voice_go_on"], "owner: wait")
        elif intent == "repeat":
            await self._say(self._part_line(), f"owner didn't hear: part {self.part + 1} again")
        elif resume and decision in ("accept", "reject"):         # his answer to "shall I go on with the terms?"
            if decision == "accept":                               # from where it stopped, not from the start
                await self._say(self._back_q(), f"yes: terms go on (part {self.part + 2})")
            else:                                                  # no more terms: the final yes
                self.part = len(self.second["groups"])
                await self._say(self.V["book_skip"], "no to more terms: asks the final yes")
        elif self._asks_rate(text):                                # the rate his booking was confirmed at
            await self._say(self._rate_line(), f"second call: asked the booking rate (part {self.part + 1})")
        elif self._asks_where(text):                               # where the shoes / helmet / plywood are found
            await self._say(f"{self._where_line(text)} {self._back_q()}", f"second call: asked where to get it (part {self.part + 1})")
        elif self._asks_amount(text, intent):                      # an amount / the payment: said again because he asked
            await self._say(self._ask_line(text), f"second call: asked about the amount / payment (part {self.part + 1})")
        elif decision == "accept":
            self.unclear = 0
            if self.part < 0:                                      # "yes, I will listen": the first part
                self.part = 0
                await self._say(self._part_line(), "yes: listens to the terms (part 1)")
            elif self.part >= len(self.second["groups"]):           # the final yes
                self.accepted = True
                await self._say(self.V["book_done"], "final yes: booking confirmed")
                await self._hang_up("terms accepted")
            else:
                self.part += 1
                await self._say(self._part_line(), f"yes: next part ({self.part + 1})")
        elif decision == "reject" and self.part < 0 and not self._clear_no(text):
            # Skipping every term needs a short, clear no. A long or mixed reply (people talking near him: "... पता नहीं
            # भाई ...") or "पता नहीं" is not one: the question is asked again.
            self.unclear += 1
            await self._say(self.V["book_listen_again"], "second call: no to listening not clear, asked again")
        elif decision == "reject" and self.part < 0:                # does not want to listen: the final yes is asked
            self.unclear, self.part = 0, len(self.second["groups"])
            await self._say(self.V["book_skip"], "no to listening: asks the final yes")
        elif decision == "reject":
            self.call_result = "terms not accepted: a person calls"
            await self._say(self.V["book_declined"], "owner said no to the terms")
            await self._hang_up(self.call_result)
        elif self.part >= 0 and (intent or self._is_question(text) or any(w in text.lower() for w in self.MORE_Q)):
            await self._second_question(text)                      # a question: a term answers it / call our agent / unrelated
        else:                                                      # words we cannot follow
            self.unclear += 1
            if self.unclear >= 2:
                self.call_result = "terms: owner needs a person"
                await self._say(self.V["end_human"], "second call: not understood twice")
                await self._hang_up(self.call_result)
            else:
                await self._say(self.V["book_listen_again" if self.part < 0 else "open_yes_no"], "second call: unclear")

    async def _second_question(self, text: str):
        """A question the rules could not answer. The model only picks which term answers it (or related / unrelated);
        the agent says our own words. No model, too slow or not sure: call our agent again."""
        got = None
        if self.co.llm.online and self.second.get("terms_en"):
            try:
                got = await asyncio.wait_for(asyncio.to_thread(self.co.llm.match_term, text, self.second["terms_en"]),
                                             cfg.LLM_WAIT_SECS + 2)      # the model's own limit is 5 s
            except asyncio.TimeoutError:
                got = None
        groups = self.second["groups"]
        if got and got.startswith("part:") and int(got[5:]) < len(groups):
            await self._say(f"{groups[int(got[5:])]} {self._back_q()}", f"second call: question answered by term {got} (LLM picked)")
        elif got == "unrelated":                                   # told so; then: shall I go on with the terms?
            await self._say(f"{self.V['book_unrelated']} {self._continue_q()}", "second call: unrelated question (LLM)")
        else:                                                      # related, or nobody could tell
            await self._say(f"{self.V['book_tell']} {self._back_q()}", f"second call: question for our agent ({got or 'no model'})")

    @staticmethod
    def _clear_no(text: str) -> bool:
        low = (text or "").lower()
        if any(w in low for w in ("पता नहीं", "नहीं पता", "pata nahi", "nahi pata", "मालूम नहीं", "maloom nahi")):
            return False                                           # "I don't know" is not a no
        return len(low.split()) <= 4

    AMOUNT_WORDS = ["kitna", "kitne", "kitni", "how much", "amount", "rate", "charge", "कितना", "कितने", "कितनी", "रुपये", "रुपए",
                    "पैसे", "पैसा", "चार्ज", "रेट", "रकम"]
    PAY_WORDS = ["payment", "पेमेंट", "भुगतान", "paisa kaise", "paise kaise", "पैसे कैसे", "पैसा कैसे", "कैसे मिलेगा", "कब मिलेगा"]

    # what the owner names -> the word for it in the terms read to him
    ITEMS = [(("मुंशि", "munshi"), "मुंशियाना"), (("प्लाई", "प्लाइ", "ply"), "प्लाईवुड"),
             (("शूज", "shoe", "जूत", "joot"), "शूज़"), (("हेलमेट", "helmet", "कैप", "cap", "टोपी"), "हेलमेट"),
             (("डाला", "डाले", "dala", "daala"), "डाला"), (("हॉल्ट", "होल्ट", "हाल्ट", "halt"), "हॉल्टिंग"),
             (("तिरपाल", "त्रिपाल", "tirpal", "tarpal"), "तिरपाल")]
    RATE_WORDS = ["रेट", "rate", "भाड़ा", "भाड़ा", "भाडा", "किराया", "kiraya", "bhada", "bhaada", "कितने में", "कितने मे",
                  "kitne me", "कितने रुपये में", "कितने का", "कितने पे", "कितने पर"]
    WHERE_WORDS = ["कहाँ मिल", "कहां मिल", "कहा मिल", "kahan mil", "kaha mil", "कहाँ से", "कहां से", "कहा से", "kahan se",
                   "kaha se", "कहाँ खरीद", "कहां खरीद", "कहाँ ख़रीद", "कहां ख़रीद", "किधर", "kidhar", "kidhr", "कहाँ पे",
                   "कहां पे", "kaha pe", "kahan pe"]

    MORE_Q = ("कैसा", "कैसी", "कैसे", "क्यों", "kaisa", "kaise", "kyon", "kyu")   # second call: these are questions too

    def _item(self, low: str) -> str | None:
        return next((word for said, word in self.ITEMS if any(w in low for w in said)), None)

    def _back_q(self) -> str:
        """After an answer: on from where it stopped. Before the terms: listen? During them: "अब अगली शर्त है: <next part>"
        (or the final yes after the last). At the final yes: the final yes again."""
        groups = self.second["groups"]
        if self.part < 0:
            return self.V["book_listen_q"]
        if self.part >= len(groups):
            return self.V["book_final_plain"]
        self.part += 1
        if self.part < len(groups):
            return f"{self._next_words()} {groups[self.part]} {self.V['book_ok']}"
        return self.V["book_final"]

    def _next_words(self) -> str:
        """"चलिए, आगे बढ़ते हैं।", "अब आगे की बात:" ...: a different one each time, as a person talks."""
        words = self.V["book_next"].split("|")
        self.nexts += 1
        return words[(self.nexts - 1) % len(words)].strip()

    def _continue_q(self) -> str:
        """After an unrelated question: shall I go on with the terms? (before them: listen? / at the end: the final yes)."""
        if self.part < 0:
            return self.V["book_listen_q"]
        if self.part >= len(self.second["groups"]):
            return self.V["book_final_plain"]
        self.resume_ask = True
        return self.V["book_continue_q"]

    def _asks_rate(self, text: str) -> bool:
        low = (text or "").lower()
        return any(w in low for w in self.RATE_WORDS) and not self._item(low) and not any(w in low for w in self.PAY_WORDS)

    def _rate_line(self) -> str:
        """The rate his booking was confirmed at: the amount he agreed with our agent (no amount is said)."""
        return f"{self.V['book_rate_told']} {self._back_q()}"

    def _where_line(self, text: str) -> str:
        """Where to buy it, with its amount from the terms ("सौ रुपये के सेफ़्टी शूज़ ... लोकल दुकानों पर मिल जाते हैं")."""
        said = self._item_said((text or "").lower())
        if not said:
            return self.second["where"]
        line = "। ".join(said) + "।"
        return line if "एजेंट" in line else f"{line} कोई दिक्कत हो तो हमारे एजेंट से बात कर लीजिए।"

    def _item_said(self, low: str) -> list[str]:
        """The sentences of the terms about the thing he named (they carry its amount)."""
        word = self._item(low)
        return [x.strip() for g in self.second["groups"] for x in g.split("।") if word and word in x] if word else []

    def _asks_where(self, text: str) -> bool:
        low = (text or "").lower()
        return bool(self.second.get("where")) and any(w in low for w in self.WHERE_WORDS)

    def _asks_amount(self, text: str, intent) -> bool:
        low = (text or "").lower()
        if self._item(low) and any(w in low for w in self.AMOUNT_WORDS):
            return True                                            # "मुंशियाना कितना है": any time
        if self.part < 0 or self.part >= len(self.second["groups"]):
            return False
        if any(w in low for w in companies.DURATION_WORDS + ["घंटे", "ghante", "kab", "कब"]) and not any(
                w in low for w in self.PAY_WORDS):
            return False                                           # "कितने दिन लगेंगे": a time, not an amount
        return (any(w in low for w in self.PAY_WORDS) and bool(self.second.get("payment"))) or self._money(low)

    MONEY_WORDS = ["रुपये", "रुपए", "पैसे", "पैसा", "चार्ज", "charge", "रेट", "rate", "रकम", "amount", "how much", "paise", "paisa"]
    HOW_MUCH = re.compile(r"(कितन\S*|kitn\S*)\s*(\S+\s+)?(देन|दें|dena|मिलेग|milega|लगेग|lagega|लेग|lega)")

    def _money(self, low: str) -> bool:
        """A question about money: money words, or "कितना देना / मिलेगा / लगेगा" ("कितने बजे" is not)."""
        return any(w in low for w in self.MONEY_WORDS) or bool(self.HOW_MUCH.search(low))

    def _ask_line(self, text: str) -> str:
        """How the payment is made; the amount he named, as read in the terms; else this part again (it has the amounts),
        or (a company whose terms carry no amounts) call our agent again."""
        low = (text or "").lower()
        if any(w in low for w in self.PAY_WORDS) and self.second.get("payment"):
            return f"{self.second['payment']} {self._back_q()}"
        if self.second.get("amounts"):
            said = self._item_said(low)
            if said:
                return "। ".join(said) + "। " + self._back_q()
            if 0 <= self.part < len(self.second["groups"]):
                return self._part_line()
        return self.V["book_rate_agent"]

    async def _truck_step(self, text: str, decision: str, reading: dict) -> bool:
        """True if this reply was used up by the truck question (nothing goes to the Coordinator yet)."""
        deal, th = self._thread()
        company = deal.load.company
        dec = reading.get("decision") or decision
        if self.truck_wait:                                   # his answer to "do you have that truck?"
            v = companies.truck_verdict(company, text, dec, asked=True, requested=companies.requested_size(deal.load),
                                        weight=deal.load.weight_tonnes)
            if v == "fits":
                self.truck_ok, self.truck_wait, held, self.truck_held = True, False, self.truck_held, ""
                await self._tell_material()
                if held.strip():
                    await self._on_owner(held)                # now the yes / price he gave first is taken
                else:                                         # he only told his truck: now the price question
                    await self._say(self._line("q_rate"), "truck right: ask for his yes to the price")
            elif v == "nofit":
                await self._truck_no_fit()
            else:
                self.truck_asks += 1
                if self.truck_asks >= 2:
                    self.call_result = "truck not confirmed: a person calls"
                    await self._say(self.V["end_human"], "truck question not answered twice")
                    await self._hang_up(self.call_result)
                else:
                    await self._say(self._truck_question(), "truck question again")
            return True
        if dec not in ("accept", "counter"):
            return False
        v = companies.truck_verdict(company, text, dec, requested=companies.requested_size(deal.load),
                                    weight=deal.load.weight_tonnes)
        if v == "fits":                                       # he named a size that fits: no need to ask
            self.truck_ok = True
            await self._tell_material()
            return False
        if v == "nofit":
            await self._truck_no_fit()
            return True
        self.truck_wait, self.truck_held = True, text
        await self._say(self._truck_question(), "truck: does he have it (size and type)")
        return True

    QUESTION_WORDS = ("कितन", "कौन", "क्या", "कहाँ", "कहां", "कब", "चाहिए", "kitn", "kaun", "kya", "kahan", "kab",
                      "chahiye", "?")

    @classmethod
    def _is_question(cls, text: str) -> bool:
        low = (text or "").lower()
        if cls._says_his_truck(low):                  # "पच्चीस टन की गाड़ी है": his truck, even with a stray "कौन" around
            return False
        return any(w in low for w in cls.QUESTION_WORDS)

    # "पच्चीस टन बारह चक्के की गाड़ी है", "मेरी गाड़ी 25 टन की है": a statement about his own truck
    HIS_TRUCK = re.compile("(टन|चक्क\\S*|फ़ीट|फ़ीट|फीट|फुट|फ़ुट|फ़ुट|ton|wheel\\S*|feet)\\s+(की|का|के|वाली)?\\s*"
                           "(गा(?:ड़|ड़|ड)ी|ट्रक|gaadi|gadi|truck)\\s+(है|हैं|हे|h|hai)(?!\\S)"
                           "|(मेरी|मेरा|हमारी|हमारा|अपनी)\\s+(गा(?:ड़|ड़|ड)ी|ट्रक)\\s+\\S+\\s+(टन|चक्क\\S*|फ़ीट|फ़ीट|फीट)", re.I)

    @classmethod
    def _says_his_truck(cls, low: str) -> bool:
        return bool(cls.HIS_TRUCK.search(low)) and "?" not in low and not re.search(r"कितन|कौन\s*स|kitn|kaun\s*s", low)

    def _truck_question(self) -> str:
        """The question the owner answers before a yes: what the load asks for (its own sizes, else the company's)."""
        L = self._thread()[0].load
        want = companies.requested_size(L)
        if want:
            kinds = [k for k, w in (("टन", "ton"), ("चक्के", "wheel"), ("फ़ुट", "feet")) if w in want]
            ask = " और ".join(f"कितने {k}" for k in kinds)
            return self._line("q_have_truck_size", size=want, ask=ask)
        return self._line(companies.truck_ask_key(L.company))

    async def _tell_material(self):
        """His truck is right: now he is told what the material is and how heavy (the load's own words)."""
        L = self._thread()[0].load
        known = len((L.material or "").strip()) > 1 and L.material.strip().lower() not in ("general", "none", "na", "n/a")
        line = self._line("truck_ok_tell" if known else "truck_ok_tell_unknown")
        await self._say(line, "truck right: tell the material and weight (payment and terms: the second call)")

    async def _truck_no_fit(self):
        self.call_result = "truck does not match"
        await self._say(self.V["truck_no_fit"], "his truck is not the size / type the company takes")
        await self._hang_up(self.call_result)

    def outcome(self) -> dict:
        out = self._outcome()
        out["big_truck"] = self.big_truck
        if self.free is not None:                       # when and where his truck will be free (the backend keeps it)
            out["free"] = self.free.result()
        return out

    def _outcome(self) -> dict:
        if self.second:
            return {"deal_state": "booked" if self.accepted else None, "thread_state": None, "booked": self.accepted,
                    "price": None, "last_offer": None, "owner_last_ask": None,
                    "call_result": "terms accepted: booking confirmed" if self.accepted
                    else self.call_result or "hung up before the final yes"}
        deal, th = self._thread()
        if deal is None:                                    # thread closed and truck released
            deal = next((d for d in self.co.deals.values() if self.truck_id in d.threads), None)
            th = deal.threads.get(self.truck_id) if deal else None
        return {"deal_state": deal.state if deal else None, "thread_state": th.state if th else None,
                "booked": bool(deal and deal.state == "booked" and deal.booked_truck == self.truck_id),
                "price": deal.price if deal and deal.booked_truck == self.truck_id else None,
                "last_offer": th.offer if th else None, "owner_last_ask": th.last_ask if th else None,
                "call_result": "booked" if deal and deal.state == "booked" and deal.booked_truck == self.truck_id
                else self.call_result or ("declined" if th and th.state in ("rejected", "over_cap") else None)}

    # ------------------------------------------------------------------ frames
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            await self.push_frame(frame, direction)
            self._max = self.create_task(self._max_timer())
            if self.co.llm.local:                            # load the model while the opening offer plays
                self._warm = self.create_task(asyncio.to_thread(self.co.llm.understand, "हाँ", "reply", 15))
            self.log.setup(self.co.trace)                    # ML price band, ceiling, opening offer
            self.co.trace = []
            self.opening = self._drain_mine()
            for text in self.opening:                        # the opening offer
                await self._say(text, "opening")
            return
        if isinstance(frame, (EndFrame, CancelFrame)):
            self._cancel_timer()
            if self._max:
                self._max.cancel()
            if self._warm:
                self._warm.cancel()
            await self.push_frame(frame, direction)
            return
        if isinstance(frame, BotStartedSpeakingFrame):
            self.agent_talking = True
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self.agent_talking = False
        if isinstance(frame, QuietSpeechFrame):
            await self._quiet_voice()
            return
        if isinstance(frame, (OwnerSpeechFrame, BotStartedSpeakingFrame, InterruptionFrame)):
            self._cancel_timer()
        elif isinstance(frame, BotStoppedSpeakingFrame) and not self.ending:
            self._cancel_timer()
            self._silence = self.create_task(self._silence_timer())
        if isinstance(frame, TranscriptionFrame) and direction == FrameDirection.DOWNSTREAM:
            await self._on_owner(frame.text, bool((frame.result or {}).get("interrupted")) if isinstance(frame.result, dict) else False)
            return
        await self.push_frame(frame, direction)

    def _state(self) -> dict:
        deal, th = self._thread()
        if th is None:
            return {"thread": "closed", "deal": deal.state if deal else None}
        return {"offer": th.offer, "round": th.round, "read-back pending": th.pending, "last ask": th.last_ask,
                "thread": th.state, "deal": deal.state}

    # ------------------------------------------------------------------ owner's questions and the fallback steps
    def _open_q(self) -> str:
        """The question the owner still has to answer; every side answer ends with it."""
        deal, th = self._thread()
        if th is None:
            return ""
        if th.pending is not None:
            return self.co._say("open_readback", "voice", price=th.pending)
        if self.last_reply == self.V["carrier_ask_rate"]:
            return self.V["open_rate"]
        if self.last_reply.endswith(self.V["open_yes_no"]):   # "…ही फ़ाइनल रेट है। हाँ या नहीं बोलिए।"
            return self.V["open_yes_no"]
        if self.last_reply.endswith(self.V["open_final"]):
            return self.V["open_final"]
        return self.V["open_offer"]

    def _line(self, key: str, **extra) -> str:
        """A template filled from the load record and the current offer (never a new price)."""
        deal, th = self._thread()
        L = deal.load
        if th.pending is not None:
            # "₹X पक्का?" is still open and a yes to it books: always ask it again. (These two already say the price.)
            open_q = self.V["open_yes_no"] if key in ("voice_repeat_short", "q_rate") else self._open_q()
        else:
            # A plain answer ("कंटेनर गाड़ी चाहिए।") stands alone; only lines that say the price ask to confirm it.
            open_q = self._open_q() if "{price}" in self.V[key] else ""
        return self.co._say(key, "voice", origin=L.origin.title(), dest=L.destination.title(),
                            weight=L.weight_tonnes, truck=L.truck_type, material=L.material,
                            date=L.pickup_date.strftime("%d %b"), days=L.payment_terms_days, company=L.company,
                            price=th.pending if th.pending is not None else th.offer, open_q=open_q, **extra).strip()

    async def _answer(self, intent: str):
        deal, th = self._thread()
        if intent == "not_free" and not self.second:       # not free now: ask where / when / return load, then close
            self.call_result = "truck not free now, call again later"
            await self._free_step(self._last_text, intent)
            return
        if intent in ENDS_CALL:                           # busy / wrong number / don't call / wants a person
            self.call_result = {"busy": "call_back_later", "wrong_number": "wrong_number",
                                "dont_call": "do_not_call", "human": "person_requested",
                                "unreachable": "not_reachable",
                                "not_free": "truck not free now, call again later"}[intent]
            if intent != "unreachable":                   # nobody to say goodbye to: it is a recording
                await self._say(self.V[f"end_{intent}"], f"owner: {intent}")
            await self._hang_up(self.call_result)
            return
        if intent == "stop":
            await self._say(self.V["voice_go_on"], "owner: wait")
            return
        if th is None:
            await self._say(self.V["voice_callback"], f"owner: {intent}, but no open offer")
            return
        if intent == "repeat":
            await self._repeat_offer()
            return
        L = deal.load
        if intent in ("truck", "truck_size") and companies.requested_size(L):      # the load's own size, then the company's
            await self._say(self._line("q_truck_req", size=companies.requested_size(L)), f"owner asked: {intent} (the load's size)")
            return
        if intent in ("payment", "other_detail"):          # the first call: the route, the load and the rate only. Payment,
            await self._say(self._line("q_agent_will_tell"), f"owner asked: {intent} (our agent tells it)")   # halting, labour ...
            return                                         # are the second call's / our agent's
        key = companies.voice_key(L.company, intent, self._last_text)     # the company's own answer (docs/companies/)
        if key:
            await self._say(self._line(key, **companies.spoken_numbers(L.company)), f"owner asked: {intent} ({L.company})")
            return
        known = len((L.material or "").strip()) > 1 and L.material.strip().lower() not in ("general", "none", "na", "n/a")
        if intent in ("material", "load") and not known:
            self.goods_asked += 1
            if self.goods_asked >= 2:                     # still wants the goods first: our agent calls him
                self.call_result = "wants_goods_details"
                await self._say(self.V["end_human"], "owner wants the goods first; not in the load record")
                await self._hang_up(self.call_result)
                return
        key = {"route": "q_route", "weight": "q_weight", "truck": "q_truck", "truck_size": "q_truck_size", "date": "q_date", "rate": "q_rate",
               "more": "q_more", "who": "q_who", "company": "q_company" if known else "q_company_unknown", "purpose": "q_purpose", "machine": "q_machine",
               "material": "q_material" if known else "q_material_unknown",
               "load": "q_load" if known else "q_load_unknown",
               "payment": "q_payment_advance" if L.payment_terms_days == 0 else "q_payment_days",
               }.get(intent, "q_agent_will_tell")         # commission, number_source, other_detail: a person tells
        await self._say(self._line(key), f"owner asked: {intent}")

    def _repeat_target(self) -> str:
        """What to say again after "आपकी बात सुनाई नहीं दी": the open question, word for word (the opening offer: short)."""
        if self.free is not None and self.free.last_q:
            return self.free.last_q
        deal, th = self._thread()
        if not self.second and th is not None and (not self.last_line or self.last_line in self.opening):
            return self._line("voice_repeat_short")
        return self.last_line

    async def _unheard(self, text: str = "", why: str = "no words came through") -> bool:
        """We are not sure what he said (no words, a yes and a no together, a long mixed reply): say so and say the
        last line again (twice at most; then the usual steps). Returns True when handled."""
        self.unheard += 1
        self.doubts += 1
        if self.doubts > cfg.DOUBT_CALL_MAX:          # a very noisy place: call back later rather than go round
            self.log.owner_turn(text, [{"step": "noisy_call_back", "why": why, "doubts": self.doubts - 1}],
                                self._state() if not self.second else {})
            self.call_result = "noisy place: call back later"
            await self._say(self.V.get("noisy_call_back", self.V["repeat_give_up"]), "noisy place: call back later")
            await self._hang_up("too noisy to hear the owner")
            return True
        target = self._repeat_target()
        if self.unheard > 2 or not target:
            return False
        self.log.owner_turn(text, [{"step": "unheard", "why": why, "times": self.unheard, "said_again": target}],
                            self._state() if not self.second else {})
        await self._say(f"{self.V.get('unheard', 'माफ़ कीजिए, आपकी बात सुनाई नहीं दी। मैंने कहा था:')} {_no_ji(target)}", f"unheard {self.unheard}: said the last line again")
        return True

    async def _free_step(self, text: str, intent: str | None):
        """One reply in the not-free questions (the first is the "not free" itself)."""
        first = self.free is None                       # the first reply was logged already (as the "not_free" intent)
        if first:
            self.free = FreeTalk(self.V)
        line, end = self.free.hear(text, intent)
        if not first:
            noted = {k: v for k, v in self.free.result().items()
                     if v not in ("", None, False, "unknown") and k not in ("owner_words", "at")}
            self.log.owner_turn(text, [{"step": "not_free", "asked": self.free.asked, "open": self.free.open,
                                        "noted": noted}], {})
        await self._say(line, "not free: closing, answers noted" if end else f"not free: asks {self.free.open}")
        if end:
            await self._hang_up(self.call_result or "truck not free now")

    async def _repeat_offer(self):
        """Owner didn't hear. 1st: the whole opening line. 2nd: short. 3rd: the line is bad, call back later."""
        self.repeats += 1
        deal, th = self._thread()
        if self.truck_wait:                               # he asks to hear the truck question again
            await self._say(self._truck_question(), "owner didn't hear: the truck question")
            return
        if self.repeats >= 3:
            self.call_result = "bad_line_retry"
            await self._say(self.V["repeat_give_up"], "owner didn't hear, 3rd time: call back later")
            await self._hang_up("bad line")
        elif self.repeats == 1 and self.opening and th.round == 0 and th.pending is None:
            for text in self.opening:
                await self._say(text, "owner didn't hear: opening again")
        else:
            await self._say(self._line("voice_repeat_short"), "owner didn't hear: short offer")

    async def _not_understood(self):
        """We heard nothing usable. No apology and no bare 'say again': a narrower question each time."""
        self.not_understood += 1
        deal, th = self._thread()
        if th is None:
            await self._say(self.V["voice_callback"], "not understood, no open offer")
        elif self.not_understood == 1:
            await self._say(self._line("q_rate"), "not understood 1: narrow question")
        elif self.not_understood == 2 and th.pending is None:
            await self._say(self._line("nu_choice"), "not understood 2: closed choice")
        elif self.not_understood == 2:
            await self._say(self._open_q(), "not understood 2: read-back again")
        else:
            self.call_result = "not_understood_person_calls"
            await self._say(self.V["nu_give_up"], "not understood 3: a person will call")
            await self._hang_up("not understood 3 times")

    async def _ask_model(self, text: str) -> dict:
        """The model's reading of a reply the rules don't understand; {} if it is off, slow or unsure.
        Runs beside the call (audio goes on) and never waits longer than cfg.LLM_WAIT_SECS."""
        if not self.co.llm.online:
            return {}
        t = time.perf_counter()
        try:
            r = await asyncio.wait_for(asyncio.to_thread(self.co.llm.understand, text, "reply", cfg.LLM_WAIT_SECS),
                                       cfg.LLM_WAIT_SECS)
        except Exception as e:                               # too slow or failed: the usual fallback line
            logger.warning(f"model gave no answer ({type(e).__name__}): using the fallback line")
            r = {}
        logger.info(f"MODEL ({time.perf_counter() - t:.1f} s): {r.get('decision', 'no answer')}")
        return r

    def _doubt(self, text: str, intent: str | None, decision: str) -> str | None:
        """Why we can't be sure what he said in the first call (None: sure enough). People talking near him mix their
        words into his: a yes and a no together, or a long reply with no clear answer in it."""
        deal, th = self._thread()
        if self.second or self.free is not None or th is None or intent is not None or not text.strip():
            return None
        if yes_and_no(text):
            return "a yes and a no in one reply"
        if (len(text.split()) > cfg.DOUBT_MAX_WORDS and decision in ("unclear", "reject")
                and not is_walkaway(text)):                 # also while his final yes is awaited: a bystander's
                                                            # "नहीं" in the chatter must not end the call
            return "a long mixed reply with no clear answer"
        return None

    async def _pick(self, text: str, why: str) -> str | None:
        """A long mixed reply: our rules cut out the pieces with important words and say what each means; the model only
        picks which piece is the owner answering the agent (or none). Returns the piece's words to go on with as his
        reply, "done" when answered here, or None (not sure: "सुनाई नहीं दी")."""
        if cfg.QWEN_PICK != "ON":
            return None
        cands = pieces(text)
        if not cands or not self.co.llm.online:
            return None
        try:
            n = await asyncio.wait_for(asyncio.to_thread(self.co.llm.pick_piece, text, self._open_q(),
                                                         [c["words"] for c in cands]), cfg.LLM_WAIT_SECS)
        except Exception as e:
            logger.warning(f"model gave no pick ({type(e).__name__})")
            n = None
        got = cands[n - 1] if isinstance(n, int) and 1 <= n <= len(cands) else None
        deal, th = self._thread()
        ok = got is not None
        if ok and got["kind"] == "accept" and th is not None and th.pending is not None:
            ok = False                      # his final yes ("पक्का?") never comes from a mixed reply: asked again
        logger.info(f"MODEL pick: {n} of {[c['words'] for c in cands]} -> {got['kind'] if ok else 'not sure'}")
        self.log.owner_turn(text, [{"step": "model_pick", "why": why, "by": "LLM", "pieces": cands, "pick": n,
                                    "used": got if ok else None}], self._state())
        if not ok:
            return None
        kind = got["kind"]
        if kind.startswith("question:") or kind == "not_free":
            self.unheard = 0
            await self._answer(kind.split(":", 1)[1] if kind.startswith("question:") else "not_free")
            return "done"
        if kind == "reject":                # a "no" picked from chatter does not end the call: yes or no, once
            self.unheard = 0
            self.not_understood = max(self.not_understood, 1)
            await self._not_understood()
            return "done"
        return got["core"]                  # accept (leads to "₹X पक्का?") or counter: his own words go on

    async def _resume(self, text: str) -> bool:
        """The agent was cut off by talk not meant for it ("चाय ले आओ"): say the cut line again. True when handled."""
        target = self._repeat_target()
        if not cfg.RESUME_AFTER_FALSE_STOP or self.resumes >= cfg.RESUME_MAX or not target:
            return False
        self.resumes += 1
        self.log.owner_turn(text, [{"step": "resume", "why": "the agent was cut off by talk not meant for it",
                                    "times": self.resumes, "said_again": target}],
                            self._state() if not self.second and self.free is None else {})
        await self._say(f"{self.V.get('resume', 'जी, तो सुनिए:')} {_no_ji(target)}", f"resume {self.resumes}: cut line again")
        return True

    async def _on_owner(self, text: str, interrupted: bool = False):
        logger.info(f"OWNER: {text}")
        self._last_text = text
        if self.ending:
            return
        self.reprompts = 0
        if not text.strip():                              # he spoke, but no words came through
            if await self._unheard(text):
                return
        elif interrupted and not meant_for_agent(text):   # the agent stopped for talk that was not meant for it
            if await self._resume(text):
                return
        intent = call_intent(text) if text.strip() else None
        decision = classify_reply(text)[0] if text.strip() else "empty"
        why = self._doubt(text, intent, decision)
        if why and not why.startswith("a yes and a no"):   # a long mixed reply: the model may find his words in it
            got = await self._pick(text, why)
            if got == "done":
                return
            if got:
                text, why = got, None
                intent, decision = call_intent(text), classify_reply(text)[0]
        if why:
            if await self._unheard(text, why):
                return
        elif text.strip():
            self.unheard = 0
        deal, th = self._thread()
        if deal:
            n = companies.mentioned_tonnes(deal.load.company, text)
            if n:
                self.big_truck = n                            # reported with the result: the load provider's chat is told
            if companies.alert_if_big_truck(deal.load, self.phone, text, "call"):
                logger.info("30 ton truck named: recorded for the field executive team")
        if self.second:
            self.log.owner_turn(text, [{"step": "second_call", "part": self.part, "of": len(self.second["groups"])}], {})
            await self._second_owner(text)
            return
        if self.free is not None:                         # answering the not-free questions
            await self._free_step(text, intent)
            return
        if self.truck_wait and intent not in ENDS_CALL and intent not in ("repeat", "stop"):
            self.log.owner_turn(text, [{"step": "truck_answer"}], self._state())
            await self._truck_step(text, decision, {})      # "तीस टन है" is his answer, not a question about our load
            return
        if (not self.truck_ok and th is not None and intent not in ENDS_CALL and intent not in ("repeat", "stop")
                and companies.sizes_in(text) and not self._is_question(text)):
            # "पच्चीस टन बारह चक्के की गाड़ी है" before we asked: he is telling his truck, not asking about ours.
            self.log.owner_turn(text, [{"step": "truck_told", "decision": decision}], self._state())
            if decision in ("accept", "counter"):            # "हाँ, पच्चीस टन है": the truck is checked, then his yes
                if await self._truck_step(text, decision, {}):
                    return
            else:
                self.truck_wait = True                       # checked like his answer to the truck question
                await self._truck_step(text, decision, {})
                return
        if (decision == "reject" and th is not None and th.pending is None and len(text.split()) > 8
                and not is_walkaway(text) and intent is None):
            # A "नहीं" inside a long, mixed reply (people talking near him) does not end the call: ask yes / no once.
            self.log.owner_turn(text, [{"step": "long_reply_no", "why": "a no inside a long reply: asked yes / no"}],
                                self._state())
            self.not_understood = max(self.not_understood, 1)
            await self._not_understood()
            return
        # Unknown words while no read-back is pending: our fallback steps. (During a read-back the Coordinator
        # has its own rule: ask "पक्का?" once more, then restate the offer.)
        lost = intent is None and (decision == "empty" or (decision == "unclear" and th is not None
                                                           and th.pending is None))
        reading = {}                                     # {} = the Coordinator must not ask the model itself
        if lost and decision == "unclear" and th is not None:
            reading = await self._ask_model(text)
            # A yes only leads to "₹X पक्का?" (the rules must hear the real yes); a counter to "the rate is fixed".
            # A no is not trusted to end the call: ask "हाँ या नहीं" instead.
            lost = reading.get("decision") not in ("accept", "counter")
        matched_by = "rules"
        if lost and th is not None and text.strip() and self.co.llm.online:
            # Words the rules don't know: the model may only name a question we already have an answer for.
            intent = await asyncio.to_thread(self.co.llm.match_question, text)
            if intent:
                lost, matched_by = False, "LLM"
        if intent or lost:
            step = {"step": "call_intent", "intent": intent or "not_understood", "by": matched_by,
                    "open_question": self._open_q(),
                    "counters": {"repeats": self.repeats, "not_understood": self.not_understood}}
            steps = [step]
            if reading:
                steps.append({"step": "understood", "by": "LLM", "decision": reading.get("decision"),
                              "amount": reading.get("amount_inr"), "raw": reading})
            self.log.owner_turn(text, steps, self._state())
            if lost:
                if reading.get("decision") == "reject":
                    self.not_understood = max(self.not_understood, 1)     # straight to the yes/no question
                await self._not_understood()
            else:
                if intent != "repeat":
                    self.repeats = 0
                self.not_understood = 0
                await self._answer(intent)
            return
        if not self.truck_ok and th is not None and await self._truck_step(text, decision, reading):
            return
        if not reading:
            self.repeats = self.not_understood = 0       # a normal reply (yes / no / price): understood
        self.co.trace = []
        self.co.carrier_reply(self.truck_id, text, reading=reading)
        replies = self._drain_mine()
        self.log.owner_turn(text, self.co.trace, self._state())
        self.co.trace = []
        deal, th = self._thread()
        for r in replies:
            await self._say(r)
        if replies:
            self.last_reply = replies[-1]
        open_ = th is not None and th.state == "open" and deal.state == "searching"
        if not replies and not open_ and not (deal and deal.state == "booked"):
            await self._say(self.V["voice_callback"], "thread closed without a message")
        if not open_:
            await self._hang_up(f"deal {deal.state if deal else '-'}, thread {th.state if th else 'closed'}")


BRAIN = TezzMaxBrain
