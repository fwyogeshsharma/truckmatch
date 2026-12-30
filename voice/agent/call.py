"""One real call through any phone "door" (Plivo, Asterisk): the same agent pipeline and the same call tracker.

A door gives:  chunks()  an async iterator of the caller's audio (16-bit, 8 kHz, mono), ending when the caller hangs up
               send(pcm) sends 20 ms of agent audio (16-bit, 8 kHz) to the caller
               clear()   tells the door to drop agent audio it has queued (owner interrupted)
Everything is saved by CallTrace in logs/calls/<date>/<call_id>/: the caller's voice per turn, the line they were
asked to say (scripted tests), what the ears heard, every rule/ML step, the agent's replies, and the full recording.
"""
import asyncio
import uuid
from datetime import date

from loguru import logger
from pipecat.frames.frames import CancelFrame, EndFrame, Frame, InputAudioRawFrame, StartFrame
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor

from voice import call_settings as cfg
from voice.agent.bot import demo_deal
from voice.agents import brain_for
from voice.agent.sim import Clock, Recorder, SimLine
from voice.agent.speech import MouthProcessor
from voice.agent.trace import CallTrace
from voice.agent.turn import HindiTurnTaker

SR = 8000


class SourceIn(FrameProcessor):
    """First in the pipeline: feeds the caller's audio in as InputAudioRawFrames and records it."""

    def __init__(self, chunks, clock: Clock, rec_holder: dict, on_hangup, **kw):
        super().__init__(**kw)
        self.chunks, self.clock, self.rec_holder, self.on_hangup = chunks, clock, rec_holder, on_hangup
        self._task = None

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if isinstance(frame, StartFrame):
            self.rec_holder["rec"] = Recorder(SR)
            await self.push_frame(frame, direction)
            self._task = self.create_task(self._read())
            return
        if isinstance(frame, (EndFrame, CancelFrame)) and self._task:
            await self.cancel_task(self._task)
        await self.push_frame(frame, direction)

    async def _read(self):
        try:
            async for pcm in self.chunks:
                self.rec_holder["rec"].add("owner", pcm, self.clock.samples)
                self.clock.samples += len(pcm) // 2
                await self.push_frame(InputAudioRawFrame(audio=pcm, sample_rate=SR, num_channels=1))
        except Exception as e:
            logger.info(f"caller audio stopped: {e!r}")
        logger.info("caller hung up")
        await self.on_hangup()


class ScriptPrompter:
    """Scripted test: shows the line to say next and tells the tracker what the caller was asked to say."""

    def __init__(self, lines: list[str], trace: CallTrace):
        # a line may carry a reading hint in English letters after "~": "नहीं~nahin"
        self.lines = [x.split("~")[0].strip() for x in lines]
        self.hints = [x.split("~")[1].strip() if "~" in x else "" for x in lines]
        self.trace, self.i = trace, 0

    def show_next(self):
        if self.i < len(self.lines):
            hint = f"   ({self.hints[self.i]})" if self.hints[self.i] else ""
            print(f"\n   >>> SAY NOW (line {self.i + 1}/{len(self.lines)}):   {self.lines[self.i]}{hint}\n", flush=True)
        else:
            print("\n   >>> Script finished: answer freely.\n", flush=True)

    def turn_taken(self):
        if self.i < len(self.lines):
            self.trace.owner_said(self.lines[self.i])
            self.i += 1
        self.show_next()


async def owner_track_report(folder, rec, vad_rows: list[dict], ears):
    """Second listen: the ears hear the owner's WHOLE side of the call in stretches (loose speech detector),
    so we can see what the per-turn clips missed. Written to owner_track.md."""
    import numpy as np
    owner = bytes(rec.owner)
    # stretches: any chunk with speech score >= 0.3 or loud, joined across gaps < 0.6 s, padded 0.3 s
    on = [r["t"] for r in vad_rows if r["vad"] >= 0.3 or r["rms"] > 800]
    segs = []
    for t in on:
        if segs and t - segs[-1][1] < 0.6:
            segs[-1][1] = t
        else:
            segs.append([t, t])
    L = ["# Owner's whole side of the call, heard again", "",
         "Loose detector (speech score >= 0.3 or loud). Compare with the turns in trace.md.", "",
         "| From (s) | To (s) | Long (s) | Max speech score | Ears heard |", "|---|---|---|---|---|"]
    for a, b in segs:
        a0, b0 = max(0.0, a - 0.35), b + 0.3
        pcm = owner[int(a0 * SR) * 2:int(b0 * SR) * 2]
        if len(pcm) < SR * 2 * 0.15:
            continue
        mx = max(r["vad"] for r in vad_rows if a - 0.05 <= r["t"] <= b + 0.05)
        text, _ = await ears.hear(pcm, SR)
        L.append(f"| {a0:.1f} | {b0:.1f} | {b0 - a0:.1f} | {mx:.2f} | {text} |")
    sp = [r for r in vad_rows if r["rms"] > 800]
    if sp:
        L += ["", f"Loud chunks (rms > 800): {len(sp)}; of them counted as speech by the detector "
                  f"(score >= threshold): {sum(r['speech'] for r in sp)} "
                  f"({100 * sum(r['speech'] for r in sp) / len(sp):.0f}%)."]
    (folder / "owner_track.md").write_text("\n".join(L) + "\n", encoding="utf-8")


async def run_call(chunks, send, clear, ears, mouth, *, mode: str, script: list[str] | None = None,
                   barge_in: bool = True, meta: dict | None = None, lead_secs: float = 0.0, deal=None,
                   later: list | None = None):
    """Runs one call to the end; returns the folder with trace.md, trace.json, audio/ and call.wav.
    later: if given, the slow owner-track report is put in it as a coroutine instead of being waited for."""
    call_id = f"{date.today():%Y%m%d}-{uuid.uuid4().hex[:6]}"
    co, truck_id = deal or demo_deal("+919800000002")        # deal: (Coordinator, truck_id) of a real load
    script = script or []
    prompter_lines = script
    script = [x.split("~")[0].strip() for x in script]
    log = CallTrace(call_id, {"mode": mode, "sample_rate": SR, "truck_id": truck_id, "script": script,
                              **(meta or {}),
                              "settings": {"vad_stop_secs": cfg.VAD_STOP_SECS, "smart_turn": cfg.SMART_TURN_ENABLED,
                                           "unfinished_extra": cfg.UNFINISHED_EXTRA_WAIT_SECS,
                                           "max_turn_wait": cfg.MAX_TURN_WAIT_SECS, "barge_in": barge_in}})
    logger.info(f"call {call_id} started ({mode})")
    prompter = ScriptPrompter(prompter_lines, log) if script else None
    turn = HindiTurnTaker(ears, barge_in=barge_in)

    def on_turn(text, info, audio, sr):
        log.turn_audio(text, info, audio, sr)
        if prompter:
            prompter.turn_taken()
    turn.on_turn_stats = on_turn
    vad_rows: list[dict] = []
    turn.on_vad = vad_rows.append
    brain = brain_for(co)(co, truck_id, log)       # the brain of the agent that built this call
    speech = MouthProcessor(mouth, cfg.AGENT_VOICE)
    speech.on_tts_stats = log.agent_audio

    clock, rec_holder, task_ref = Clock(), {"trace": log}, {}

    async def on_hangup():
        if task_ref.get("task"):
            await task_ref["task"].cancel()              # nobody is listening: drop what is still to be said

    line = SimLine(clock, rec_holder, send=send, clear=clear, lead_secs=lead_secs)
    task = PipelineTask(Pipeline([SourceIn(chunks, clock, rec_holder, on_hangup), turn, brain, speech, line]),
                        params=PipelineParams(audio_in_sample_rate=SR, audio_out_sample_rate=SR),
                        idle_timeout_secs=cfg.MAX_CALL_SECS + 30)
    task_ref["task"] = task
    if prompter:
        print("\n   Listen to the agent's offer, then say each line when it appears.", flush=True)
        prompter.show_next()
    await PipelineRunner(handle_sigint=False).run(task)
    folder = log.save({**brain.outcome(), **turn.noise_info()})
    rec_holder["rec"].save(folder / "call.wav")
    if vad_rows:
        import csv
        with open(folder / "vad.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(vad_rows[0]))
            w.writeheader(); w.writerows(vad_rows)

    async def report():
        try:
            await owner_track_report(folder, rec_holder["rec"], vad_rows, ears)
        except Exception as e:
            logger.warning(f"owner track report failed: {e!r}")
    if later is None:
        await report()
    else:
        later.append(report())
    print(f"\nCALL TRACE: {folder / 'trace.md'}", flush=True)
    return folder
