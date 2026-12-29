"""Run the TruckMatch voice agent on one demo call.

  python -m voice.agent.bot sim     simulated owner + phone line (no mic needed); records logs/calls/<date>/<id>.wav
  python -m voice.agent.bot local   talk to the agent with the laptop mic and speakers (use headphones)
  python -m voice.agent.bot devices list audio devices; pick them with --mic N --speaker N

Options: --phone (8 kHz like Plivo)  --noise 0.01  --no-barge-in  --script "line|line|..."
Needs the ears and mouth services: bash voice/start_services.sh
"""
import argparse
import asyncio
import sys
import uuid
from datetime import date, timedelta

from loguru import logger
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.runner import PipelineRunner
from pipecat.pipeline.task import PipelineParams, PipelineTask

from truckmatch.agents import Coordinator
from truckmatch.schemas import Load, Truck
from voice import call_settings as cfg
from voice.agent.brain import TruckMatchBrain
from voice.agent.trace import CallTrace
from voice.agent.clients import Ears, Mouth
from voice.agent.speech import MouthProcessor
from voice.agent.turn import HindiTurnTaker

DEFAULT_SCRIPT = [
    "नहीं",                          # plain no -> agent asks for the owner's rate
    "सत्तर… हज़ार लगेगा",              # 1 s pause after a bare number -> agent must wait ("sounds unfinished")
    "ठीक है",                        # agrees to the counter -> read-back "₹X पक्का?"
    "हाँ पक्का",                      # clear yes -> booked, agent hangs up
]


def demo_deal(phone: str) -> tuple[Coordinator, str]:
    """One load and one truck, like tests/test_engine._pair: Pune -> Chennai, 12 t container."""
    ref = date.today() + timedelta(days=2)
    load = Load("L1", "S1", "Apex", "+919800000001", "pune", "chennai", 12, "container", ref,
                material="paint")
    truck = Truck("T1", "O1", "Ramesh Yadav", phone, "MH12AB1234", "container", 15, "pune", ref,
                  ["chennai"], rating=4.5, trips_completed=30, kyc_verified=True)
    co = Coordinator()
    co.voice_phones.add(phone)
    co.add_trucks([truck])
    co.post_load(load)
    co.shipper_reply("L1", "ok")                 # shipper approves: the owner gets the opening offer
    co.outbox = [m for m in co.outbox if m.role == "carrier"]
    return co, "T1"


async def main(a):
    sr = 8000 if a.phone else 16000
    ears, mouth = Ears(), Mouth()
    call_id = f"{date.today():%Y%m%d}-{uuid.uuid4().hex[:6]}"
    co, truck_id = demo_deal("+919800000002")
    log = CallTrace(call_id, {"mode": a.mode, "sample_rate": sr, "truck_id": truck_id,
                            "settings": {"vad_stop_secs": cfg.VAD_STOP_SECS, "smart_turn": cfg.SMART_TURN_ENABLED,
                                         "unfinished_extra": cfg.UNFINISHED_EXTRA_WAIT_SECS,
                                         "max_turn_wait": cfg.MAX_TURN_WAIT_SECS, "barge_in": not a.no_barge_in}})
    turn = HindiTurnTaker(ears, barge_in=not a.no_barge_in)
    turn.on_turn_stats = log.turn_audio
    brain = TruckMatchBrain(co, truck_id, log)
    speech = MouthProcessor(mouth, cfg.AGENT_VOICE)
    speech.on_tts_stats = log.agent_audio

    rec_holder = {"trace": log}
    if a.mode == "sim":
        from voice.agent.sim import Clock, SimLine, SimOwner
        clock = Clock()
        script = [] if a.script == "-" else a.script.split("|") if a.script else DEFAULT_SCRIPT
        log.data["script"] = script
        procs = [SimOwner(script, mouth, clock, rec_holder, noise=a.noise), turn, brain, speech,
                 SimLine(clock, rec_holder)]
    else:
        from pipecat.transports.local.audio import LocalAudioTransport, LocalAudioTransportParams
        transport = LocalAudioTransport(LocalAudioTransportParams(
            audio_in_enabled=True, audio_out_enabled=True, audio_in_sample_rate=sr, audio_out_sample_rate=sr,
            input_device_index=a.mic, output_device_index=a.speaker))
        procs = [transport.input(), turn, brain, speech, transport.output()]

    task = PipelineTask(Pipeline(procs), params=PipelineParams(audio_in_sample_rate=sr, audio_out_sample_rate=sr),
                        idle_timeout_secs=cfg.MAX_CALL_SECS + 30)
    await PipelineRunner(handle_sigint=a.mode == "local").run(task)
    brain.saved = log.save({**brain.outcome(), **turn.noise_info()})          # after the run, so the last line's audio is included
    if rec_holder.get("rec") and brain.saved:
        wav = brain.saved / "call.wav"
        rec_holder["rec"].save(wav)
        logger.info(f"recording: {wav}")
    if brain.saved:
        print(f"\nCALL TRACE: {brain.saved / 'trace.md'}")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["sim", "local", "devices"])
    p.add_argument("--mic", type=int, default=None, help="local: input device number (see: bot devices)")
    p.add_argument("--speaker", type=int, default=None, help="local: output device number")
    p.add_argument("--phone", action="store_true", help="8 kHz end to end, like a Plivo call")
    p.add_argument("--noise", type=float, default=0.0, help="sim: background noise level, e.g. 0.01")
    p.add_argument("--no-barge-in", action="store_true", help="owner cannot interrupt (laptop speakers, no headphones)")
    p.add_argument("--script", default="", help='sim: owner replies separated by "|"; "-" = owner never answers')
    p.add_argument("--debug", action="store_true")
    a = p.parse_args()
    if a.mode == "devices":
        import pyaudio
        pa = pyaudio.PyAudio()
        for i in range(pa.get_device_count()):
            d = pa.get_device_info_by_index(i)
            if d.get("hostApi") == pa.get_default_host_api_info()["index"]:
                kind = ("mic " if d["maxInputChannels"] else "") + ("speaker" if d["maxOutputChannels"] else "")
                print(f"{i:3d}  {kind:12s} {d['name']}")
        raise SystemExit
    logger.remove()
    logger.add(sys.stderr, level="DEBUG" if a.debug else "INFO",
               filter=lambda r: r["name"].startswith("voice") or r["level"].no >= 30 or "pipecat" not in r["name"])
    asyncio.run(main(a))
