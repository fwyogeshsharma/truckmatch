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
import re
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
from voice.agent.barge import meant_for_agent
from voice.agent.clients import Ears, to_16k
from voice.agent.frames import OwnerSpeechFrame, QuietSpeechFrame


GREETING = re.compile(r"हैलो|हेलो|हलो|hello|नमस्ते|नमस्कार|हाँ जी|हां जी|जी बोलिए|हाँ बोलिए|हां बोलिए|कौन")


class HindiTurnTaker(FrameProcessor):
    def __init__(self, ears: Ears, barge_in: bool = True, **kw):
        super().__init__(**kw)
        self.ears, self.barge_in = ears, barge_in
        self.sr = 16000
        self.vad: SileroVADAnalyzer | None = None
        self.turn_model = LocalSmartTurnAnalyzerV3(sample_rate=16000)   # bundled smart-turn-v3.2-cpu.onnx
        self.turn_model.set_sample_rate(16000)
        self._pending = b""
        self.voice_filter = None               # VoxLock (cfg.VOXLOCK = "ON"): cleans the owner's audio before the VAD
        self._raw = b""                        # audio waiting to be cleaned (cfg.VOXLOCK_CHUNK_MS at a time)
        self._reset_turn()
        self.bot_speaking = False
        self._check: asyncio.Task | None = None
        self.on_turn_stats = None              # callback(text, info, audio, sample_rate) for the call trace
        self.on_vad = None                     # callback(row: dict) every VAD chunk, for the full test tracker
        self.samples_seen = 0
        # Background talk: the owner's own voice level (the loudest turn taken so far) and what was ignored.
        self.owner_db: float | None = None
        self.owner_levels: list[float] = []   # loudness of his last replies (owner_db is their median)
        self.quiet_streak = 0                  # quiet turns ignored in a row
        self.ignored_quiet = 0                 # turns dropped as someone else's (much quieter) voice
        self.empty_turns = 0                   # speech the ears turned into no words
        self.pickup_hello: float | None = None  # level of his greeting over the opening, if one was heard
        self.forced_turns = 0                  # turns ended at MAX_TURN_HARD_SECS with no pause (talk all around)
        self.floor = []                        # loudness (dBFS) of non-speech chunks while the agent is silent
        self.bot_chunks = self.bot_voiced = 0  # chunks while the agent talks / of them, speech on the line
        self.recent_power = []                 # last ~0.3 s of chunk power: the gate judges this, not one 32 ms chunk
        self.voiced = []                       # loudness of recent speech chunks: before the owner's first answer,
                                               # the loudest voice on the line is taken as his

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
        self.turn_peak_db = -120.0     # the loudest chunk of speech in this turn
        self.turn_levels = []          # the 0.3 s loudness of each speech chunk taken in this turn (see _finish)
        self.forced = False            # no pause for MAX_TURN_HARD_SECS: checked and answered without one
        self.told_speaking = 0.0       # seconds into the turn when the brain was last told "still speaking"
        self.barge_checks = 0          # talk over the agent turned into words this turn (BARGE_WORD_CHECK)
        self.barge_next = 0.0          # speech seconds at which the next of those checks may start
        self.barge_task: asyncio.Task | None = None
        self.turn_serial = getattr(self, "turn_serial", 0) + 1   # a check that finishes late knows its turn

    # ------------------------------------------------------------------ frames
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            self.sr = frame.audio_in_sample_rate or 16000
            self.vad = SileroVADAnalyzer(sample_rate=self.sr)
            self.vad.set_sample_rate(self.sr)
            if cfg.VOXLOCK == "ON" and self.voice_filter is None:
                from voice.agent.voice_filter import VoiceFilter
                self.voice_filter = VoiceFilter(self.sr)
            self.chunk_bytes = self.vad.num_frames_required() * 2
            self.chunk_secs = self.vad.num_frames_required() / self.sr
            # Wake the ears up now: their first request is slow (3 s seen), the owner's first answer must not be.
            self.create_task(self.ears.hear(b"\0\0" * self.sr, self.sr))
        elif isinstance(frame, BotStartedSpeakingFrame):
            self.bot_speaking = True
            # The owner went on talking while the agent's answer was being prepared ("सत्तर… हज़ार"): the agent
            # must not talk over him. Stop it; his new words become the next turn.
            if self.in_turn and self.barge_in and not self.interrupted and self.speech_total >= cfg.VAD_START_SECS:
                if cfg.BARGE_WORD_CHECK:
                    # People talk around him all the time: the agent stops only if the talk is meant for it
                    # ("सत्तर… हज़ार" yes, "चाय ले आओ" no). The words are checked while the agent starts its line.
                    await self.push_frame(frame, direction)
                    level = float(np.percentile(self.turn_levels, cfg.BARGE_LEVEL)) if self.turn_levels else -120.0
                    if (not self._too_quiet(level, cfg.BARGE_BELOW_OWNER_DB if self.owner_db is not None else None)
                            and (self.barge_task is None or self.barge_task.done())):
                        self.barge_checks += 1
                        self.barge_next = self.speech_total + cfg.BARGE_RECHECK_SECS
                        self.barge_task = self.create_task(self._barge_check(bytes(self.turn_audio), self.turn_serial))
                    return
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
        if self.voice_filter is not None:            # other voices turned down first (in a thread: CPU work)
            self._raw += pcm
            n = int(cfg.VOXLOCK_CHUNK_MS / 1000 * self.sr) * 2
            if len(self._raw) < n:
                return
            pcm, self._raw = await asyncio.to_thread(self.voice_filter.run, self._raw), b""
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

    @staticmethod
    def _db(chunk: bytes) -> float:
        x = np.frombuffer(chunk, np.int16).astype(np.float32)
        return 20 * np.log10(np.sqrt(np.mean(x * x)) / 32768.0 + 1e-9) if len(x) else -120.0

    def _owner_ref(self) -> float | None:
        """The owner's voice level: from his answers, else the loud end of the speech heard so far (1 s at least)."""
        if self.owner_db is not None:
            return self.owner_db
        recent = self.voiced[-int(cfg.OWNER_GUESS_SECS / self.chunk_secs):]   # 5 s: his voice is the loud part of it
        return float(np.percentile(recent, 75)) if len(recent) >= 30 else None

    def _too_quiet(self, level_db: float, margin: float | None = None) -> bool:
        """Someone else's voice: far below the owner's own level, or below any voice on a phone."""
        if level_db < cfg.MIN_SPEECH_DBFS:
            return True
        ref = self._owner_ref()
        return ref is not None and level_db < ref - (cfg.QUIET_BELOW_OWNER_DB if margin is None else margin)

    def _quiet_turn(self):
        self.ignored_quiet += 1
        self.quiet_streak += 1
        if self.quiet_streak >= cfg.QUIET_RELEARN_AFTER:  # nothing but "quiet" turns: he moved the phone away
            logger.info(f"{self.quiet_streak} quiet turns in a row: learning the owner's level again")
            self.owner_db, self.owner_levels, self.voiced, self.quiet_streak = None, [], [], 0

    def _taken_turn(self, level: float, text: str):
        """A turn taken as the owner's: his level is the median of his last replies (one loud turn cannot move it)."""
        self.quiet_streak = 0
        if text.strip():
            self.owner_levels = (self.owner_levels + [level])[-cfg.OWNER_LEVEL_TURNS:]
            self.owner_db = float(np.median(self.owner_levels))
        else:
            self.empty_turns += 1

    def background_talk(self) -> bool:
        """People talking around the owner: speech on the line during much of the agent's own talking."""
        return (self.bot_chunks * self.chunk_secs >= cfg.BACKGROUND_TALK_MIN_SECS
                and self.bot_voiced / self.bot_chunks > cfg.BACKGROUND_TALK_SHARE)

    def noisy(self) -> bool:
        """The call had background talk or noise: a yes from it is marked "check" in the chat."""
        floor = float(np.median(self.floor)) if len(self.floor) >= 20 else -120.0
        return (self.ignored_quiet > 0 or self.empty_turns > 0 or self.forced_turns > 0 or floor > cfg.NOISY_FLOOR_DBFS
                or self.background_talk())

    def noise_info(self) -> dict:
        floor = float(np.median(self.floor)) if self.floor else None
        return {"noisy": self.noisy(), "ignored_quiet_turns": self.ignored_quiet, "empty_turns": self.empty_turns, "no_pause_turns": self.forced_turns,
                "background_talk": self.background_talk(),
                "noise_floor_dbfs": round(floor, 1) if floor is not None else None,
                "owner_voice_dbfs": round(self.owner_db, 1) if self.owner_db is not None else None,
                "voxlock": cfg.VOXLOCK,
                "voice_filter_speed": round(self.voice_filter.speed(), 2) if getattr(self, "voice_filter", None) else None}

    async def _on_chunk(self, chunk: bytes, speech: bool):
        dt = self.chunk_secs
        level = self._db(chunk)
        if self.bot_speaking:                            # the owner rarely talks over the agent; people around him do
            self.bot_chunks += 1
            self.bot_voiced += int(speech)
        # Loudness over the last ~0.3 s: the gap inside "प-क्का" or a soft syllable of the owner is not cut out
        # (one 32 ms chunk of it can be 30 dB down), while people talking near him stay below the line.
        self.recent_power = (self.recent_power + [10 ** (level / 10)])[-max(1, int(0.3 / self.chunk_secs)):]
        smooth = 10 * np.log10(np.mean(self.recent_power) + 1e-12)
        if speech:
            self.voiced = (self.voiced + [smooth])[-1000:]
            # People talking near the owner: their (much quieter) voices are not speech for turn-taking, or the
            # turn would never end while they talk and the owner's answer would wait for ever.
            if self.background_talk() and self._too_quiet(smooth):
                speech = False
        if speech:
            self.turn_peak_db = max(self.turn_peak_db, level)
            self.turn_levels.append(smooth)
        elif not self.bot_speaking and not self.in_turn:
            self.floor = (self.floor + [level])[-2000:]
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
            now = len(self.turn_audio) / 2 / self.sr
            if now - self.told_speaking >= 1.5:          # a long turn (talk all around): the brain's silence timer
                self.told_speaking = now                 # must not fire "are you there?" while someone is speaking
                await self.push_frame(OwnerSpeechFrame())
            if self.silence_run >= cfg.VAD_STOP_SECS:                     # owner continued after a pause
                logger.debug(f"owner resumed after {self.silence_run:.2f}s pause")
                if (len(self.turn_audio) / 2 / self.sr > cfg.MAX_TURN_AUDIO_SECS
                        and self._check is not None and not self._check.done()):
                    # A long turn (talk all around): the check already running is used, or every new pause would
                    # start a slower check on a longer recording and the owner would never be answered.
                    self.forced = True
                else:
                    self.check_gen += 1
                    self.result = None
                await self.push_frame(OwnerSpeechFrame())
            self.silence_run = 0.0
            if not self.forced and len(self.turn_audio) / 2 / self.sr > cfg.MAX_TURN_HARD_SECS:
                # People talking all around with no pause: the turn would never end and the owner never be answered.
                self.forced = True
                self.forced_turns += 1
                logger.info(f"no pause for {cfg.MAX_TURN_HARD_SECS:.0f} s: turn checked without one")
                self.check_gen += 1
                self._check = self.create_task(self._run_check(bytes(self.turn_audio), self.check_gen))
            if self.bot_speaking and self.barge_in and not self.interrupted and self._may_interrupt():
                if not cfg.BARGE_WORD_CHECK:
                    self.interrupted = True
                    logger.info("owner interrupted the agent")
                    await self.broadcast_interruption()
                elif ((self.barge_task is None or self.barge_task.done()) and self.barge_checks < cfg.BARGE_MAX_CHECKS
                      and self.speech_total >= self.barge_next):
                    self.barge_checks += 1
                    self.barge_next = self.speech_total + cfg.BARGE_RECHECK_SECS
                    self.barge_task = self.create_task(self._barge_check(bytes(self.turn_audio), self.turn_serial))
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

    def _may_interrupt(self) -> bool:
        """Talk over the agent long and loud enough to stop it. Loudness: the steady level of this talk (not its one
        loudest 32 ms chunk), within BARGE_BELOW_OWNER_DB of the owner. Before his level is known: longer talk."""
        known = self.owner_db is not None
        if self.speech_total < (cfg.MIN_INTERRUPTION_SECS if known else cfg.MIN_INTERRUPTION_SECS_FIRST):
            return False
        level = float(np.percentile(self.turn_levels, cfg.BARGE_LEVEL)) if self.turn_levels else self.turn_peak_db
        return not self._too_quiet(level, cfg.BARGE_BELOW_OWNER_DB if known else None)

    async def _barge_check(self, audio: bytes, serial: int):
        """The talk over the agent, in words: the agent stops only for words meant for it (voice/agent/barge.py)."""
        t = time.perf_counter()
        text, _ = await self.ears.hear(audio, self.sr)
        meant = meant_for_agent(text)
        logger.info(f"talk over the agent ({time.perf_counter() - t:.2f} s): '{text}' -> "
                    f"{'meant for the agent: stop' if meant else 'not for the agent: go on'}")
        if meant and serial == self.turn_serial and self.in_turn and self.bot_speaking and not self.interrupted:
            self.interrupted = True
            logger.info("owner interrupted the agent")
            await self.broadcast_interruption()

    async def _run_check(self, audio: bytes, gen: int):
        a16 = np.frombuffer(to_16k(audio, self.sr), np.int16).astype(np.float32) / 32768.0
        t = time.perf_counter()
        turn_p = (await asyncio.to_thread(self.turn_model._predict_endpoint, a16))["probability"] \
            if cfg.SMART_TURN_ENABLED else 1.0
        text, stt_secs = await self.ears.hear(audio, self.sr)
        retried = False
        n_words = len(text.split())
        empty = not text.strip() and self.speech_total >= cfg.STT_RETRY_MIN_SPEECH_SECS
        few = (n_words and self.speech_total >= cfg.STT_FEW_WORDS_MIN_SPEECH_SECS
               and n_words / self.speech_total < cfg.STT_FEW_WORDS_PER_SEC)
        if cfg.STT_EMPTY_RETRY and (empty or few) and gen == self.check_gen:
            # He spoke but the ears gave nothing / too few words: the same audio once more with silence around it.
            pad = b"\0\0" * int(cfg.STT_RETRY_PAD_SECS * self.sr)
            again, more = await self.ears.hear(pad + audio + pad, self.sr)
            stt_secs += more
            retried = True
            logger.info(f"ears heard {'nothing' if empty else repr(text)}: padded and sent again -> '{again}'")
            if len(again.split()) > n_words:
                text = again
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
                "stt_secs": round(stt_secs, 2), "check_secs": round(time.perf_counter() - t, 2), "stt_retry": retried}
        logger.info(f"turn check: '{text}' {info}")
        if gen == self.check_gen and self.in_turn:
            self.result = (gen, text, hold, info)
            if self.silence_run >= hold or self.forced:  # the check took longer than the hold (or no pause): answer now
                await self._finish()

    async def _finish(self):
        if not self.in_turn:
            return
        gen, text, hold, info = self.result if self.result else (0, "", 0, {})
        over_bot = self.bot_speaking and not self.interrupted
        audio = bytes(self.turn_audio)
        # The loud end of the turn (90th percentile of its 0.3 s loudness): the owner is the loudest voice when he
        # speaks. Not the median (with people talking all around, most of a turn is them) and not one 32 ms peak.
        level = float(np.percentile(self.turn_levels, 90)) if self.turn_levels else -120.0
        info = dict(info, speech_secs=round(self.speech_total, 2), interrupted=self.interrupted,
                    wait_after_speech=round(self.silence_run, 2), voice_dbfs=round(level, 1),
                    owner_dbfs=round(self.owner_db, 1) if self.owner_db is not None else None)
        self._reset_turn()
        if over_bot:                                      # "haan"/"hmm" while the agent talked: ignore
            if (self.owner_db is None and self.pickup_hello is None and text.strip()
                    and GREETING.search(text) and level >= cfg.MIN_SPEECH_DBFS):
                self.pickup_hello = level                 # his "हैलो" at pickup: the first guess of his voice level
                self.owner_levels, self.owner_db = [level], level
                logger.info(f"owner's level from his greeting over the agent: {level:.1f} dBFS")
            logger.info(f"ignored speech over the agent: '{text}'")
            return
        if self._too_quiet(level):                        # someone near the owner, not the owner: not his answer
            self._quiet_turn()
            logger.info(f"ignored quiet speech ({level:.1f} dBFS, owner {self.owner_db}): '{text}'")
            if self.on_turn_stats:
                self.on_turn_stats(text, dict(info, ignored="too quiet: background voice"), audio, self.sr)
            await self.push_frame(QuietSpeechFrame())     # the brain may ask the owner to repeat
            return
        self._taken_turn(level, text)
        if self.on_turn_stats:
            self.on_turn_stats(text, info, audio, self.sr)
        await self.push_frame(TranscriptionFrame(text=text, user_id="owner",
                                                 timestamp=time.strftime("%Y-%m-%dT%H:%M:%S"), language="hi",
                                                 result={"interrupted": info.get("interrupted", False)}))
