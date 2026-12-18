"""HTTP clients for the ears (speech-to-text) and mouth (text-to-speech) services."""
import time

import httpx
import numpy as np
from scipy.signal import resample_poly

from voice import call_settings as cfg


def to_16k(pcm: bytes, sr: int) -> bytes:
    if sr == 16000:
        return pcm
    a = np.frombuffer(pcm, np.int16).astype(np.float32)
    g = np.gcd(sr, 16000)
    a = resample_poly(a, 16000 // g, sr // g)
    return np.clip(a, -32768, 32767).astype(np.int16).tobytes()


class Ears:
    def __init__(self, url: str = cfg.EARS_URL):
        self.c = httpx.AsyncClient(base_url=url, timeout=20)

    async def hear(self, pcm: bytes, sr: int) -> tuple[str, float]:
        t = time.perf_counter()
        r = await self.c.post("/stt", content=to_16k(pcm, sr))
        r.raise_for_status()
        return r.json()["text"], time.perf_counter() - t


class Mouth:
    def __init__(self, url: str = cfg.MOUTH_URL):
        self.c = httpx.AsyncClient(base_url=url, timeout=60)
        self.cache: dict[tuple, bytes] = {}     # lines made before the call (opening offer): played at once

    async def say(self, text: str, sr: int, voice: str = cfg.AGENT_VOICE) -> tuple[bytes, float]:
        t = time.perf_counter()
        hit = self.cache.get((text, sr, voice))
        if hit is not None:
            return hit, time.perf_counter() - t
        r = await self.c.post("/tts", json={"text": text, "voice": voice, "sample_rate": sr})
        r.raise_for_status()
        return r.content, time.perf_counter() - t

    async def prepare(self, text: str, sr: int, voice: str = cfg.AGENT_VOICE):
        """Make a line now and keep it, so saying it later costs nothing."""
        pcm, _ = await self.say(text, sr, voice)
        self.cache[(text, sr, voice)] = pcm
