"""Voice filter: VoxLock keeps the owner's voice and turns other voices down, live (cfg.VOXLOCK = "ON").

It finds the caller by itself: audio passes through until one voice stands out (4-5 s of talk), then it isolates
him. Runs before the VAD and the ears (voice/agent/turn.py). Model files: models/voxlock (enroll.onnx, chunk_int8.onnx),
from https://github.com/k2-fsa/sherpa-onnx/releases/tag/speech-enhancement-models (sherpa-onnx-voxlock-int8).
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
from loguru import logger

from voice import call_settings as cfg


class VoiceFilter:
    def __init__(self, sample_rate: int):
        import sherpa_onnx as so
        d = Path(cfg.VOXLOCK_DIR)
        self.sr = sample_rate
        self.den = so.OnlineSpeechDenoiser(so.OnlineSpeechDenoiserConfig(model=so.OfflineSpeechDenoiserModelConfig(
            num_threads=cfg.VOXLOCK_THREADS,
            voxlock=so.OfflineSpeechDenoiserVoxLockModelConfig(enroll_model=str(d / "enroll.onnx"),
                                                               chunk_model=str(d / "chunk_int8.onnx"), voice_sample=""))))
        self.secs_in = self.secs_cpu = 0.0
        logger.info(f"voice filter: VoxLock on ({cfg.VOXLOCK_THREADS} threads, {cfg.VOXLOCK_CHUNK_MS} ms pieces)")

    def run(self, pcm: bytes) -> bytes:
        """16-bit PCM in, the same amount of cleaned 16-bit PCM out over time (a few ms behind)."""
        t = time.perf_counter()
        x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768.0
        r = self.den.run(x, self.sr)
        y = np.asarray(r.samples, np.float32)
        if r.sample_rate != self.sr and len(y):
            y = np.interp(np.arange(0, len(y), r.sample_rate / self.sr), np.arange(len(y)), y).astype(np.float32)
        self.secs_in += len(x) / self.sr
        self.secs_cpu += time.perf_counter() - t
        return (np.clip(y, -1, 1) * 32767).astype(np.int16).tobytes()

    def speed(self) -> float:
        """CPU seconds per second of audio so far (below 1 keeps up with the call)."""
        return self.secs_cpu / self.secs_in if self.secs_in else 0.0
