"""HindiTurnTaker: decides when the truck owner has finished speaking, then hands the words to the brain.

The rules are the ones tested on Hindi phone audio (docs/call-manager-research.md, 16 Dec 2026):
  1. Silero VAD: speech when confidence >= 0.7; a turn starts after 0.2 s of speech.
  2. After 0.8 s of silence (VAD_STOP_SECS) the turn *may* be over. Then, in parallel:
       - Smart Turn v3 judges from the audio whether the owner sounds finished;
       - the ears (IndicConformer) transcribe the turn so far.
  3. The turn ends:
       - at 0.8 s if Smart Turn says finished and the words don't sound unfinished;
       - at 0.8 + 0.7 s if the words stop on a bare number / "lakh" / "aur" / a filler (hindi.sounds_unfinished);
       - at 0.8 s also when Smart Turn is unsure but the words are already a complete answer
         (classify_reply: a yes, a no or a price): "हाँ पक्का" should not wait 2.5 s;
       - at 2.5 s (MAX_TURN_WAIT_SECS) if Smart Turn says not finished and the words are unclear.
     If the owner speaks again before that, the turn simply continues ("अड़तालीस… हज़ार पाँच सौ").
  4. While the agent is talking, the owner interrupts it only with about 2 words (0.8 s) of speech;
     a short "haan" / "hmm" over the agent is ignored.
All timing runs on the audio clock (the transport streams audio continuously, silence included).
"""
import asyncio
import time

import numpy as np
from loguru import logger
from pipecat.audio.turn.smart_turn.local_smart_turn_v3 import LocalSmartTurnAnalyzerV3
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, Frame, InputAudioRawFrame,
                                   StartFrame, TranscriptionFrame)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from truckmatch.hindi import sounds_unfinished
from truckmatch.llm import classify_reply
from truckmatch.owner_queries import call_intent
from voice import call_settings as cfg
from voice.agent.clients import Ears, to_16k
from voice.agent.frames import OwnerSpeechFrame


class HindiTurnTaker(FrameProcessor):
    def __init__(self, ears: Ears, barge_in: bool = True, **kw):
        super().__init__(**kw)
        self.ears, self.barge_in = ears, barge_in
        self.sr = 16000
        self.vad: SileroVADAnalyzer | None = None
        self.turn_model = LocalSmartTurnAnalyzerV3(sample_rate=16000)   # bundled smart-turn-v3.2-cpu.onnx
        self.turn_model.set_sample_rate(16000)
        self._pending = b""
        self._reset_turn()
        self.bot_speaking = False
        self._check: asyncio.Task | None = None
        self.on_turn_stats = None              # callback(text, info, audio, sample_rate) for the call trace
        self.on_vad = None                     # callback(row: dict) every VAD chunk, for the full test tracker
        self.samples_seen = 0

    # ------------------------------------------------------------------ state
    def _reset_turn(self):
        self.in_turn = False
        self.turn_audio = bytearray()
        self.speech_run = 0.0          # seconds of continuous speech
        self.silence_run = 0.0         # seconds of continuous silence inside the turn
        self.speech_total = 0.0        # seconds of speech in this turn
        self.preroll = bytearray()
        self.interrupted = False
        self.started_over_bot = False
        self.result = None             # (text, hold_secs, info) from the last check
        self.check_gen = 0             # bumps when the owner speaks again: older checks are stale

    # ------------------------------------------------------------------ frames
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            self.sr = frame.audio_in_sample_rate or 16000
            self.vad = SileroVADAnalyzer(sample_rate=self.sr)
            self.vad.set_sample_rate(self.sr)
            self.chunk_bytes = self.vad.num_frames_required() * 2
            self.chunk_secs = self.vad.num_frames_required() / self.sr
            # Wake the ears up now: their first request is slow (3 s seen), the owner's first answer must not be.
            self.create_task(self.ears.hear(b"\0\0" * self.sr, self.sr))
        elif isinstance(frame, BotStartedSpeakingFrame):
            self.bot_speaking = True
            # The owner went on talking while the agent's answer was being prepared ("सत्तर… हज़ार"): the agent
            # must not talk over him. Stop it; his new words become the next turn.
            if self.in_turn and self.barge_in and not self.interrupted and self.speech_total >= cfg.VAD_START_SECS:
                self.interrupted = True
                logger.info("owner was still talking when the agent started: agent stops")
                await self.push_frame(frame, direction)
                await self.broadcast_interruption()
                return
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self.bot_speaking = False
        if isinstance(frame, InputAudioRawFrame) and direction == FrameDirection.DOWNSTREAM:
            await self._on_audio(frame.audio)
            return                                   # raw owner audio stops here
        await self.push_frame(frame, direction)

    async def _on_audio(self, pcm: bytes):
        if self.vad is None:
            return
        self._pending += pcm
        while len(self._pending) >= self.chunk_bytes:
            chunk, self._pending = self._pending[:self.chunk_bytes], self._pending[self.chunk_bytes:]
            conf = float(np.asarray(self.vad.voice_confidence(chunk)).reshape(-1)[0])
            self.samples_seen += len(chunk) // 2
            if self.on_vad:
                x = np.frombuffer(chunk, np.int16).astype(np.float32)
                self.on_vad({"t": round(self.samples_seen / self.sr, 3), "rms": int(np.sqrt(np.mean(x * x))),
                             "vad": round(conf, 3), "speech": int(conf >= cfg.VAD_CONFIDENCE),
                             "in_turn": int(self.in_turn), "agent_speaking": int(self.bot_speaking)})
            await self._on_chunk(chunk, conf >= cfg.VAD_CONFIDENCE)

    async def _on_chunk(self, chunk: bytes, speech: bool):
        dt = self.chunk_secs
        if not self.in_turn:
            self.preroll += chunk
            self.preroll = self.preroll[-int(0.4 * self.sr) * 2:]          # keep 0.4 s before the start
            self.speech_run = self.speech_run + dt if speech else 0.0
            if self.speech_run >= cfg.VAD_START_SECS:
                self.in_turn, self.turn_audio = True, bytearray(self.preroll)
                self.speech_total, self.silence_run = self.speech_run, 0.0
                self.started_over_bot = self.bot_speaking
                self.turn_t0 = time.perf_counter()
                await self.push_frame(OwnerSpeechFrame())
            return

        self.turn_audio += chunk
        if speech:
            self.speech_run += dt
            self.speech_total += dt
            if self.silence_run >= cfg.VAD_STOP_SECS:                     # owner continued after a pause
                logger.debug(f"owner resumed after {self.silence_run:.2f}s pause")
                self.check_gen += 1
                self.result = None
                await self.push_frame(OwnerSpeechFrame())
            self.silence_run = 0.0
            if (self.bot_speaking and self.barge_in and not self.interrupted
                    and self.speech_total >= cfg.MIN_INTERRUPTION_SECS):
                self.interrupted = True
                logger.info("owner interrupted the agent")
                await self.broadcast_interruption()
            return

        self.speech_run = 0.0
        self.silence_run += dt
        if self.silence_run >= cfg.VAD_STOP_SECS and self.silence_run - dt < cfg.VAD_STOP_SECS:
            gen = self.check_gen
            self._check = self.create_task(self._run_check(bytes(self.turn_audio), gen))
        if self.result and self.result[0] == self.check_gen and self.silence_run >= self.result[2]:
            await self._finish()
        elif self.silence_run >= cfg.MAX_TURN_WAIT_SECS + 5:                # ears never answered
            logger.warning("turn check timed out")
            await self._finish()

    async def _run_check(self, audio: bytes, gen: int):
        a16 = np.frombuffer(to_16k(audio, self.sr), np.int16).astype(np.float32) / 32768.0
        t = time.perf_counter()
        turn_p = (await asyncio.to_thread(self.turn_model._predict_endpoint, a16))["probability"] \
            if cfg.SMART_TURN_ENABLED else 1.0
        text, stt_secs = await self.ears.hear(audio, self.sr)
        unfinished = sounds_unfinished(text)
        decision, amount = classify_reply(text)
        # The words already make a complete answer (yes / no / a price): no need to wait for Smart Turn.
        text_complete = (decision in ("accept", "reject") or (decision == "counter" and bool(amount))
                         or call_intent(text) is not None)        # "रुक जा", "सुनाई नहीं दे रहा", "हैलो"
        long_turn = len(audio) / 2 / self.sr > cfg.MAX_TURN_AUDIO_SECS
        if long_turn:
            # Owner has talked a long time with short pauses (repeated "हैलो"s): answer now. Waiting longer made
            # every check re-hear a longer recording, slower each time (0.5 s -> 8 s) until it timed out.
            hold = cfg.VAD_STOP_SECS
        elif unfinished:
            hold = cfg.VAD_STOP_SECS + cfg.UNFINISHED_EXTRA_WAIT_SECS
        elif turn_p > 0.5 or text_complete:
            hold = cfg.VAD_STOP_SECS
        else:
            hold = cfg.MAX_TURN_WAIT_SECS
        info = {"smart_turn_p": round(turn_p, 2), "sounds_unfinished": unfinished, "text_complete": text_complete,
                "hold_secs": hold, "long_turn": long_turn,
                "stt_secs": round(stt_secs, 2), "check_secs": round(time.perf_counter() - t, 2)}
        logger.info(f"turn check: '{text}' {info}")
        if gen == self.check_gen and self.in_turn:
            self.result = (gen, text, hold, info)
            if self.silence_run >= hold:                 # the check took longer than the hold: answer now
                await self._finish()

    async def _finish(self):
        if not self.in_turn:
            return
        gen, text, hold, info = self.result if self.result else (0, "", 0, {})
        over_bot = self.bot_speaking and not self.interrupted
        audio = bytes(self.turn_audio)
        info = dict(info, speech_secs=round(self.speech_total, 2), interrupted=self.interrupted,
                    wait_after_speech=round(self.silence_run, 2))
        self._reset_turn()
        if over_bot:                                      # "haan"/"hmm" while the agent talked: ignore
            logger.info(f"ignored short speech over the agent: '{text}'")
            return
        if self.on_turn_stats:
            self.on_turn_stats(text, info, audio, self.sr)
        await self.push_frame(TranscriptionFrame(text=text, user_id="owner",
                                                 timestamp=time.strftime("%Y-%m-%dT%H:%M:%S"), language="hi"))
