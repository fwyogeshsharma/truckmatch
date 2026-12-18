"""TruckMatchBrain: the owner's words -> Coordinator (rules + ML limits) -> what the agent says next.

Also runs the call itself: opening line, "are you there?" after silence, hanging up when the deal is booked
or closed, and the call log (one JSON file per call in logs/calls/<date>/, no database).
"""
import asyncio
import time

from loguru import logger
from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, CancelFrame, EndFrame, Frame,
                                   InterruptionFrame, StartFrame, TranscriptionFrame, TTSSpeakFrame,
                                   EndWorkerFrame)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from truckmatch.agents import Coordinator
from truckmatch.llm import T
from voice import call_settings as cfg
from voice.agent.frames import OwnerSpeechFrame
from voice.agent.trace import CallTrace


class TruckMatchBrain(FrameProcessor):
    def __init__(self, co: Coordinator, truck_id: str, log: CallTrace, **kw):
        super().__init__(**kw)
        self.co, self.truck_id, self.log = co, truck_id, log
        self.phone = co.trucks[truck_id].phone
        self.reprompts = 0
        self.ending = False
        self._silence: asyncio.Task | None = None
        self._max: asyncio.Task | None = None
        self.saved = None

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
        self.log.agent_line(text, why)
        logger.info(f"AGENT: {text}")
        await self.push_frame(TTSSpeakFrame(text=text))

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
        if self.reprompts < cfg.SILENCE_REPROMPTS:
            self.reprompts += 1
            await self._say(T["voice"]["voice_are_you_there"], "silence")
        else:
            await self._say(T["voice"]["voice_bye_silent"], "silence")
            await self._hang_up("owner silent")

    async def _max_timer(self):
        await asyncio.sleep(cfg.MAX_CALL_SECS)
        await self._say(T["voice"]["voice_callback"], "max call length")
        await self._hang_up("max call length")

    def outcome(self) -> dict:
        deal, th = self._thread()
        if deal is None:                                    # thread closed and truck released
            deal = next((d for d in self.co.deals.values() if self.truck_id in d.threads), None)
            th = deal.threads.get(self.truck_id) if deal else None
        return {"deal_state": deal.state if deal else None, "thread_state": th.state if th else None,
                "booked": bool(deal and deal.state == "booked" and deal.booked_truck == self.truck_id),
                "price": deal.price if deal and deal.booked_truck == self.truck_id else None,
                "last_offer": th.offer if th else None, "owner_last_ask": th.last_ask if th else None}

    # ------------------------------------------------------------------ frames
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            await self.push_frame(frame, direction)
            self._max = self.create_task(self._max_timer())
            self.log.setup(self.co.trace)                    # ML price band, ceiling, opening offer
            self.co.trace = []
            for text in self._drain_mine():                  # the opening offer
                await self._say(text, "opening")
            return
        if isinstance(frame, (EndFrame, CancelFrame)):
            self._cancel_timer()
            if self._max:
                self._max.cancel()
            await self.push_frame(frame, direction)
            return
        if isinstance(frame, (OwnerSpeechFrame, BotStartedSpeakingFrame, InterruptionFrame)):
            self._cancel_timer()
        elif isinstance(frame, BotStoppedSpeakingFrame) and not self.ending:
            self._cancel_timer()
            self._silence = self.create_task(self._silence_timer())
        if isinstance(frame, TranscriptionFrame) and direction == FrameDirection.DOWNSTREAM:
            await self._on_owner(frame.text)
            return
        await self.push_frame(frame, direction)

    def _state(self) -> dict:
        deal, th = self._thread()
        if th is None:
            return {"thread": "closed", "deal": deal.state if deal else None}
        return {"offer": th.offer, "round": th.round, "read-back pending": th.pending, "last ask": th.last_ask,
                "thread": th.state, "deal": deal.state}

    async def _on_owner(self, text: str):
        logger.info(f"OWNER: {text}")
        if self.ending:
            return
        if not text.strip():
            self.log.owner_turn(text, [], self._state())
            await self._say(T["voice"]["voice_didnt_catch"], "empty transcript")
            return
        self.reprompts = 0
        self.co.trace = []
        self.co.carrier_reply(self.truck_id, text)
        replies = self._drain_mine()
        self.log.owner_turn(text, self.co.trace, self._state())
        self.co.trace = []
        deal, th = self._thread()
        for r in replies:
            await self._say(r)
        open_ = th is not None and th.state == "open" and deal.state == "searching"
        if not replies and not open_ and not (deal and deal.state == "booked"):
            await self._say(T["voice"]["voice_callback"], "thread closed without a message")
        if not open_:
            await self._hang_up(f"deal {deal.state if deal else '-'}, thread {th.state if th else 'closed'}")
