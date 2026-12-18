"""Simulated phone call for testing without a microphone or phone: a scripted owner and a fake phone line.

SimOwner   (first in the pipeline): streams owner audio in real time, 20 ms frames, silence in between.
           After the agent stops speaking it waits a moment and says its next scripted reply (made by the mouth
           service in a male voice). "…" inside a reply is a 1 s pause, to test mid-number pauses.
           A reply starting with "!" is said 1.2 s into the agent's next line, to test interruption.
SimLine    (last in the pipeline): plays the agent's audio in real time, sends BotStarted/StoppedSpeaking,
           stops on interruption, and records both sides to a stereo WAV (left owner, right agent).
"""
import asyncio
import wave
from pathlib import Path

import numpy as np
from loguru import logger
from pipecat.frames.frames import (BotStartedSpeakingFrame, BotStoppedSpeakingFrame, CancelFrame, EndFrame, Frame,
                                   InputAudioRawFrame, InterruptionFrame, OutputAudioRawFrame, StartFrame)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from voice.agent.clients import Mouth

FRAME_SECS = 0.02


class Recorder:
    def __init__(self, sr: int):
        self.sr, self.owner, self.agent = sr, bytearray(), bytearray()

    def add(self, which: str, pcm: bytes, at_sample: int):
        buf = self.owner if which == "owner" else self.agent
        end = at_sample * 2 + len(pcm)
        if len(buf) < end:
            buf.extend(b"\0" * (end - len(buf)))
        buf[at_sample * 2:end] = pcm

    def save(self, path):
        """call.wav: both voices mixed, in both ears (normal listening).
        call_stereo.wav: owner left, agent right (to tell them apart)."""
        n = max(len(self.owner), len(self.agent)) // 2
        o = np.zeros(n, np.float32); a = np.zeros(n, np.float32)
        o[:len(self.owner) // 2] = np.frombuffer(bytes(self.owner), np.int16)
        a[:len(self.agent) // 2] = np.frombuffer(bytes(self.agent), np.int16)
        mix = o + a
        peak = np.abs(mix).max() or 1.0
        mix = (mix * min(1.0, 29000 / peak)).astype(np.int16)
        path = Path(path)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(self.sr)
            w.writeframes(mix.tobytes())
        with wave.open(str(path.with_name(path.stem + "_stereo.wav")), "wb") as w:
            w.setnchannels(2); w.setsampwidth(2); w.setframerate(self.sr)
            w.writeframes(np.stack([o, a], 1).astype(np.int16).tobytes())


def _trim(pcm: bytes, db: float = -40) -> bytes:
    a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
    loud = np.flatnonzero(np.abs(a) > 10 ** (db / 20))
    return pcm if not len(loud) else pcm[loud[0] * 2:(loud[-1] + 1) * 2]


class Clock:
    """Shared sample counter: the simulated call's timeline."""
    def __init__(self):
        self.samples = 0


class SimOwner(FrameProcessor):
    def __init__(self, script: list[str], mouth: Mouth, clock: Clock, rec_holder: dict, noise: float = 0.0, **kw):
        super().__init__(**kw)
        self.script, self.mouth, self.clock, self.rec_holder, self.noise = list(script), mouth, clock, rec_holder, noise
        self.sr = 16000
        self.queue: list[bytes] = []
        self.bot_speaking = False
        self.bot_stopped_at = None
        self.bot_started_at = None
        self.said_at = -1                  # when the owner last finished a line: wait for a new agent line after it
        self.clips: list[bytes] = []
        self._task = None
        self.rng = np.random.default_rng(1)

    async def _make_clips(self):
        for line in self.script:
            parts = [p.strip() for p in line.lstrip("!").split("…") if p.strip()]
            pcm = b""
            for i, p in enumerate(parts):
                a, _ = await self.mouth.say(p, self.sr, voice="male")
                a = _trim(a) if len(parts) > 1 else a          # exact pause: drop the voice's own edge silence
                pcm += a + (b"\0\0" * int(1.0 * self.sr) if i < len(parts) - 1 else b"")
            self.clips.append(pcm)

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            self.sr = frame.audio_in_sample_rate
            self.rec_holder["rec"] = Recorder(self.sr)
            await self._make_clips()
            await self.push_frame(frame, direction)
            self._task = self.create_task(self._stream())
            return
        if isinstance(frame, BotStartedSpeakingFrame):
            self.bot_speaking, self.bot_started_at = True, self.clock.samples
        elif isinstance(frame, BotStoppedSpeakingFrame):
            self.bot_speaking, self.bot_stopped_at = False, self.clock.samples
        if isinstance(frame, (EndFrame, CancelFrame)) and self._task:
            await self.cancel_task(self._task)
        await self.push_frame(frame, direction)

    def _next_due(self) -> bool:
        if not self.script or self.queue:
            return False
        nxt = self.script[0]
        if nxt.startswith("!"):                    # interrupt: 1.2 s into the agent's next line
            return (self.bot_speaking and self.bot_started_at > self.said_at
                    and self.clock.samples - self.bot_started_at >= int(1.2 * self.sr))
        return (not self.bot_speaking and self.bot_stopped_at is not None and self.bot_stopped_at > self.said_at
                and self.clock.samples - self.bot_stopped_at >= int(0.6 * self.sr))

    async def _stream(self):
        n = int(self.sr * FRAME_SECS)
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        k = 0
        while True:
            if self._next_due():
                line, clip = self.script.pop(0), self.clips.pop(0)
                logger.info(f"SIM OWNER says: {line}")
                if self.rec_holder.get("trace"):
                    self.rec_holder["trace"].owner_said(line.lstrip("!"))
                self.queue = [clip[i:i + n * 2] for i in range(0, len(clip), n * 2)]
            if self.queue:
                pcm = self.queue.pop(0)
                pcm = pcm + b"\0" * (n * 2 - len(pcm))
                if not self.queue:
                    self.said_at = self.clock.samples
            else:
                pcm = b"\0\0" * n
            if self.noise:
                a = np.frombuffer(pcm, np.int16).astype(np.float32)
                a += self.rng.normal(0, self.noise * 32767, n)
                pcm = np.clip(a, -32768, 32767).astype(np.int16).tobytes()
            rec = self.rec_holder.get("rec")
            if rec:
                rec.add("owner", pcm, self.clock.samples)
            await self.push_frame(InputAudioRawFrame(audio=pcm, sample_rate=self.sr, num_channels=1))
            self.clock.samples += n
            k += 1
            await asyncio.sleep(max(0.0, t0 + k * FRAME_SECS - loop.time()))


class SimLine(FrameProcessor):
    def __init__(self, clock: Clock, rec_holder: dict, send=None, clear=None, lead_secs: float = 0.0, **kw):
        super().__init__(**kw)
        self.clock, self.rec_holder = clock, rec_holder
        self.send = send             # real phone line: async callback that sends each 20 ms packet to the caller
        self.clear = clear           # real phone line: async callback that drops audio queued at the far end
        self.lead = int(lead_secs / FRAME_SECS)   # packets sent ahead at the start of each line (network jitter cushion)
        self.buf = bytearray()
        self.sr = 16000
        self.speaking = False
        self._task = None
        self.end_frame = None
        self.cursor = 0          # where the agent's next sound goes in the recording (continuous while speaking)

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            self.sr = frame.audio_out_sample_rate
            await self.push_frame(frame, direction)
            self._task = self.create_task(self._play())
            return
        if isinstance(frame, InterruptionFrame):
            self.buf.clear()
            if self.clear:
                try:
                    await self.clear()
                except Exception:
                    pass
        if isinstance(frame, OutputAudioRawFrame):
            self.buf += frame.audio
            return
        if isinstance(frame, EndFrame):                 # let the last words play out, then end
            while self.buf or self.speaking:
                await asyncio.sleep(0.05)
            if self._task:
                await self.cancel_task(self._task)
        await self.push_frame(frame, direction)

    async def _play(self):
        """Plays the agent's audio in real time in exact 20 ms steps (a real phone line needs steady packets)."""
        n = int(self.sr * FRAME_SECS)
        quiet = 0
        loop = asyncio.get_running_loop()
        nxt = loop.time()
        credit = 0
        while True:
            if self.buf:
                pcm, self.buf[:] = bytes(self.buf[:n * 2]), self.buf[n * 2:]
                pcm = pcm + b"\0" * (n * 2 - len(pcm))
                if not self.speaking:
                    self.speaking = True
                    credit = self.lead
                    self.cursor = max(self.cursor, self.clock.samples)
                    await self.push_frame(BotStartedSpeakingFrame(), FrameDirection.UPSTREAM)
                rec = self.rec_holder.get("rec")
                if rec:
                    rec.add("agent", pcm, self.cursor)
                self.cursor += len(pcm) // 2
                if self.send:
                    try:
                        await self.send(pcm)
                    except Exception:                        # caller gone
                        self.buf.clear()
                quiet = 0
            elif self.speaking:
                quiet += 1
                if quiet * FRAME_SECS >= 0.3:
                    self.speaking = False
                    await self.push_frame(BotStoppedSpeakingFrame(), FrameDirection.UPSTREAM)
            if credit > 0 and self.buf:                      # send the first packets of a line ahead of time
                credit -= 1
                continue
            nxt += FRAME_SECS
            delay = nxt - loop.time()
            if delay < -0.2:                                 # fell far behind (busy CPU): resync, don't burst
                nxt, delay = loop.time(), 0
            await asyncio.sleep(max(0.0, delay))
