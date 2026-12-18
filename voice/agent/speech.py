"""MouthProcessor: TTSSpeakFrame -> mouth service -> audio frames for the transport output.

Interruptions are handled by Pipecat: an InterruptionFrame clears queued speech and the transport's buffer.
"""
import asyncio
import re

from loguru import logger
from pipecat.frames.frames import Frame, StartFrame, TTSAudioRawFrame, TTSSpeakFrame, TTSStartedFrame, TTSStoppedFrame
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from voice.agent.clients import Mouth


class MouthProcessor(FrameProcessor):
    def __init__(self, mouth: Mouth, voice: str, **kw):
        super().__init__(**kw)
        self.mouth, self.voice, self.sr = mouth, voice, 16000
        self.on_tts_stats = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            self.sr = frame.audio_out_sample_rate or 16000
        if isinstance(frame, TTSSpeakFrame):
            # Sentence by sentence: the first sentence plays while the next one is being made, so the owner
            # hears the agent sooner (a long offer took 2.3 s to make in one piece on the laptop CPU).
            sentences = [x.strip() for x in re.split(r"(?<=[।?!])\s+", frame.text) if x.strip()]
            await self.push_frame(TTSStartedFrame())
            nxt = asyncio.ensure_future(self.mouth.say(sentences[0], self.sr, self.voice))
            step = int(self.sr * 0.04) * 2                                   # 40 ms frames
            try:
                for i, sent in enumerate(sentences):
                    pcm, secs = await nxt
                    if i + 1 < len(sentences):
                        nxt = asyncio.ensure_future(self.mouth.say(sentences[i + 1], self.sr, self.voice))
                    if self.on_tts_stats:
                        self.on_tts_stats(frame.text, sent, secs, pcm, self.sr)
                    for j in range(0, len(pcm), step):
                        await self.push_frame(TTSAudioRawFrame(audio=pcm[j:j + step], sample_rate=self.sr,
                                                               num_channels=1))
            except asyncio.CancelledError:                                    # interrupted
                nxt.cancel()
                raise
            except Exception as e:
                logger.error(f"mouth failed: {e}")
            await self.push_frame(TTSStoppedFrame())
            return
        await self.push_frame(frame, direction)
