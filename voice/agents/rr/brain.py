"""RR agent's brain: how an RR call runs, owner's words in, next line out.

Its own job is the check-in call: the driver of a confirmed booking is asked where he is now. He says a village, a town or a
highway; the brain keeps what he said (cleaned of "मैं अभी ... के पास हूँ") and the server finds it on the map. Every other
call (price, terms) runs as the TezzMax brain does, so every fix to those reaches this brain too.
"""
from loguru import logger

from truckmatch.owner_queries import ENDS_CALL, call_intent
from truckmatch.trip import clean_place
from voice.agents.tezzmax.brain import TezzMaxBrain

ASKS_BEFORE_GIVING_UP = 3          # the place is asked this many times in all (the opening question is the first)


class RRBrain(TezzMaxBrain):
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.checkin = getattr(self.co, "checkin", None)      # set when this call is the check-in call
        self.place = ""                                       # what the driver said, cleaned: the name of the place
        self.place_said = ""                                  # exactly what he said
        self.place_asks = 1

    # ------------------------------------------------------------------ the check-in call
    async def _on_owner(self, text: str):
        if not self.checkin:
            return await super()._on_owner(text)
        logger.info(f"OWNER: {text}")
        self._last_text = text
        if self.ending:
            return
        self.reprompts = 0
        intent = call_intent(text) if text.strip() else None
        if intent in ENDS_CALL:                               # busy / wrong number / don't call / wants a person
            self.call_result = {"busy": "call_back_later", "wrong_number": "wrong_number", "dont_call": "do_not_call",
                                "human": "person_requested", "unreachable": "not_reachable",
                                "not_free": "truck not free now, call again later"}[intent]
            self.log.owner_turn(text, [{"step": "checkin", "intent": intent}], {})
            if intent != "unreachable":
                await self._say(self.V[f"end_{intent}"], f"owner: {intent}")
            await self._hang_up(self.call_result)
            return
        place = clean_place(text)
        self.log.owner_turn(text, [{"step": "checkin_place", "place": place or None, "asked": self.place_asks}], {})
        if place:
            self.place, self.place_said = place, text.strip()
            self.call_result = "location told"
            await self._say(self.V["checkin_thanks"], f"the driver said where he is: {place}")
            await self._hang_up("location told")
            return
        if self.place_asks >= ASKS_BEFORE_GIVING_UP:
            self.call_result = "location not told"
            await self._say(self.V["checkin_give_up"], "no place after 3 asks: call again later")
            await self._hang_up("location not told")
            return
        self.place_asks += 1
        await self._say(self.V["checkin_ask_again" if self.place_asks == 2 else "checkin_ask_landmark"],
                        "no place in his reply: asked again")

    async def _silence_timer(self):
        if not self.checkin:
            return await super()._silence_timer()
        import asyncio
        from voice import call_settings as cfg
        await asyncio.sleep(cfg.SILENCE_REPROMPT_SECS)
        if self.ending:
            return
        self.reprompts += 1
        if self.reprompts == 1:
            await self._say(self.V["checkin_ask_again"], "silence 1: the question again")
        elif self.reprompts <= 1 + cfg.SILENCE_REPROMPTS:
            await self._say(self.V["voice_are_you_there"], "silence 2: are you there")
        else:
            self.call_result = "no_answer_retry"
            await self._say(self.V["voice_bye_silent"], "silence 3: call back later")
            await self._hang_up("owner silent")

    def _outcome(self) -> dict:
        if not self.checkin:
            return super()._outcome()
        return {"deal_state": None, "thread_state": None, "booked": False, "price": None, "last_offer": None,
                "owner_last_ask": None, "call_result": self.call_result or "hung up before telling where he is",
                "place": self.place, "place_said": self.place_said}


BRAIN = RRBrain
