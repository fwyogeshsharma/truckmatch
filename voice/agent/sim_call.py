"""Test calls over a real mobile SIM: phone <-> Bluetooth (Windows Phone Link) <-> this laptop <-> agent.

    python -m voice.agent.sim_call                         scripted lines (shown on screen)
    python -m voice.agent.sim_call --script -              free talk

    Phone 2 (you, the truck owner)  <-- mobile call (SIM) -->  Phone 1 (SIM, paired in Phone Link)
    Phone Link plays the call on the laptop speaker  -> the agent records that sound (Windows "loopback")
    The agent speaks into "CABLE Input"  -> Phone Link's microphone is "CABLE Output" (the Windows default mic)

Steps: start this script, then place the call between the two phones and take it in Phone Link on the laptop.
The agent waits for the owner's "हेलो", then starts (like a real outgoing call). When the agent says goodbye,
hang up the phone. TESTING ONLY: automated calls from an ordinary SIM to strangers risk the number being blocked (TRAI).
Everything is saved in logs/calls/<date>/<call_id>/ like every other test (said vs heard, your voice per turn).
"""
import argparse
import asyncio
import sys
import time

import numpy as np
import pyaudiowpatch as pa
from loguru import logger
from scipy.signal import firwin, lfilter

from voice.agent.call import run_call
from voice.agent.clients import Ears, Mouth
from voice.agent.plivo_call import CALL_SCRIPT, services_ok, summary

SR = 8000
_print = print


def print(*args, **kw):                               # what the window shows also goes to logs/sim_call_last.log
    _print(*args, **kw)
    logger.info(" ".join(str(x) for x in args).strip())


class Down:
    """Device rate float -> 8 kHz mono int16 (phone-band filter, state kept across blocks)."""
    def __init__(self, dev_sr: int):
        self.f = dev_sr // SR
        self.taps = firwin(121, 3400, fs=dev_sr) if self.f > 1 else None
        self.zi, self.phase = (np.zeros(120) if self.f > 1 else None), 0

    def __call__(self, x: np.ndarray) -> bytes:
        if self.f > 1:
            y, self.zi = lfilter(self.taps, 1.0, x, zi=self.zi)
            x = y[self.phase::self.f]
            self.phase = (self.phase - len(y)) % self.f
        return (np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes()


class Up:
    """8 kHz mono int16 -> device rate float (zero-stuff + filter, state kept)."""
    def __init__(self, dev_sr: int):
        self.f = dev_sr // SR
        self.taps = firwin(121, 3400, fs=dev_sr) if self.f > 1 else None
        self.zi = np.zeros(120) if self.f > 1 else None

    def __call__(self, pcm: bytes) -> np.ndarray:
        x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        if self.f == 1:
            return x
        z = np.zeros(len(x) * self.f, np.float32)
        z[::self.f] = x * self.f
        y, self.zi = lfilter(self.taps, 1.0, z, zi=self.zi)
        return y.astype(np.float32)


def _wasapi(p):
    w = p.get_host_api_info_by_type(pa.paWASAPI)
    return w, [p.get_device_info_by_index(i) for i in range(p.get_device_count())
               if p.get_device_info_by_index(i)["hostApi"] == w["index"]]


def find_hands_free(p):
    """The phone's own call audio (Bluetooth hands-free): only present while a call is connected."""
    _, devs = _wasapi(p)
    hin = next((d for d in devs if "Hands-Free" in d["name"] and d["maxInputChannels"] > 0
                and "Loopback" not in d["name"]), None)
    hout = next((d for d in devs if "Hands-Free" in d["name"] and d["maxOutputChannels"] > 0), None)
    return hin, hout


def find_devices(p: pa.PyAudio):
    w, devs = _wasapi(p)
    spk = p.get_device_info_by_index(w["defaultOutputDevice"])
    loop = next((d for d in p.get_loopback_device_info_generator() if spk["name"] in d["name"]), None)
    cable = next((d for d in devs if d["name"].startswith("CABLE Input") and "Loopback" not in d["name"]), None)
    mic = p.get_device_info_by_index(w["defaultInputDevice"])
    return spk, loop, cable, mic


async def pick_route(a):
    """Direct: the phone's hands-free devices (preferred). Fallback: speaker loopback + virtual cable."""
    if a.route in ("auto", "direct"):
        print("Waiting for the call to connect (Phone Link -> Calls -> dial the owner phone)...", flush=True)
        t0 = time.time()
        while time.time() - t0 < (3600 if a.route == "direct" else 600):
            p = pa.PyAudio()
            hin, hout = find_hands_free(p)
            if hin and hout:
                print(f"Call connected. Direct route:\n  agent hears : {hin['name']}\n  agent speaks: {hout['name']}",
                      flush=True)
                return p, hin, hout, "direct (phone hands-free devices)"
            p.terminate()
            await asyncio.sleep(1.0)
        print("Phone hands-free devices did not appear: using the fallback route.", flush=True)
    p = pa.PyAudio()
    spk, loop, cable, mic = find_devices(p)
    if not loop or not cable:
        sys.exit("Need the speaker loopback and 'CABLE Input' (VB-Audio Virtual Cable).")
    print(f"Fallback route:\n  agent hears : {loop['name']}\n  agent speaks: {cable['name']}\n"
          f"  (Phone Link microphone must be CABLE Output; default mic now: {mic['name']})", flush=True)
    return p, loop, cable, "fallback (speaker loopback + virtual cable)"


async def prepare(ears: Ears, mouth: Mouth, deal=None):
    """Warm up both services and make the opening offer now, so the agent answers the owner's "hello" at once."""
    import re
    from voice import call_settings as cfg
    from voice.agent.bot import demo_deal
    t = time.perf_counter()
    await ears.hear(b"\0" * SR, SR)
    co, _ = deal or demo_deal("+919800000002")
    for m in co.outbox:
        for s in re.split(r"(?<=[।?!])\s+", m.text):
            if s.strip():
                await mouth.prepare(s.strip(), SR, cfg.AGENT_VOICE)
    print(f"Opening offer ready ({time.perf_counter() - t:.1f} s): the agent will answer 'hello' at once.", flush=True)


async def one_call(a, p, dev_in, dev_out, route: str, ears: Ears, mouth: Mouth, live=None, start_after: float = 0.0):
    """One call on already chosen devices: wait for the owner's hello, run the agent, save everything.

    live()       optional: False once the phone call has ended (the watcher's call detector). Without it the call
                 ends when the agent says goodbye.
    start_after  if > 0: also start when the line has been fully quiet this many seconds (owner waits for us).
    Returns the call folder, or None when the call ended before anyone spoke.
    """
    in_sr, out_sr = int(dev_in["defaultSampleRate"]), int(dev_out["defaultSampleRate"])
    aio = asyncio.get_running_loop()
    record_raw = {"on": True}
    q: asyncio.Queue = asyncio.Queue()
    down, up = Down(in_sr), Up(out_sr)
    in_ch = dev_in["maxInputChannels"]
    out_ch = int(dev_out["maxOutputChannels"])
    outbuf = np.zeros(0, np.float32)
    raw = []                                           # the line at device quality, for the tracker
    is_live = live or (lambda: True)

    def on_in(data, frames, info, status):
        x = np.frombuffer(data, np.float32).reshape(-1, in_ch).mean(axis=1)
        if record_raw["on"]:
            raw.append((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())
        aio.call_soon_threadsafe(q.put_nowait, down(x))
        return (None, pa.paContinue)

    def on_out(data, frames, info, status):
        nonlocal outbuf
        n = frames
        chunk, outbuf = outbuf[:n], outbuf[n:]
        if len(chunk) < n:
            chunk = np.concatenate([chunk, np.zeros(n - len(chunk), np.float32)])
        return (np.repeat(chunk[:, None], out_ch, axis=1).astype(np.float32).tobytes(), pa.paContinue)

    s_in = p.open(format=pa.paFloat32, channels=in_ch, rate=in_sr, input=True, frames_per_buffer=in_sr // 50,
                  input_device_index=dev_in["index"], stream_callback=on_in)
    s_out = p.open(format=pa.paFloat32, channels=out_ch, rate=out_sr, output=True, frames_per_buffer=out_sr // 50,
                   output_device_index=dev_out["index"], stream_callback=on_out)
    ended = {"v": False}
    folder = None
    try:
        # wait for the owner's "hello" (call connected), then a short pause
        extra = f", or after {start_after:.0f} s of silence" if start_after > 0 else ""
        print(f"\nWhen the owner says 'हेलो' (hello){extra}, the agent starts.", flush=True)
        # A human voice, not just sound: Phone Link's ringtone plays on the same speaker and used to start the agent
        # while the phone was still ringing (call 20261218-1ba06b). Silero VAD says speech / not speech.
        from pipecat.audio.vad.silero import SileroVADAnalyzer
        vad = SileroVADAnalyzer(sample_rate=SR)
        vad.set_sample_rate(SR)
        step = vad.num_frames_required() * 2
        dt = step / 2 / SR
        pend = b""
        voiced, quiet, heard_hello = 0.0, 0.0, False
        last_sound = time.monotonic()                 # loopback sends nothing while the line is silent: use the clock
        while not (heard_hello and quiet > 0.3):
            if not is_live():
                print("Call ended before anyone spoke.", flush=True)
                return None
            if start_after > 0 and not heard_hello and time.monotonic() - last_sound > start_after:
                print(f"Line quiet for {start_after:.0f} s: agent starts.", flush=True)
                break
            try:
                pend += await asyncio.wait_for(q.get(), 0.25)
            except asyncio.TimeoutError:
                continue
            while len(pend) >= step and not (heard_hello and quiet > 0.3):
                chunk, pend = pend[:step], pend[step:]
                x = np.frombuffer(chunk, np.int16).astype(np.float32)
                if np.sqrt(np.mean(x * x)) > 300:     # any real sound (ringback tone, music, voice) resets the clock
                    last_sound = time.monotonic()
                conf = float(np.asarray(vad.voice_confidence(chunk)).reshape(-1)[0])
                if conf >= 0.7:
                    voiced, quiet = voiced + dt, 0.0
                    heard_hello = heard_hello or voiced > 0.2
                else:
                    quiet += dt
                    if not heard_hello and quiet > 0.5:
                        voiced = 0.0                  # a short blip, not a "hello": start counting again
        else:
            print("Hello heard: agent starts.", flush=True)
        while not q.empty():
            q.get_nowait()

        async def chunks():
            # Windows sends nothing from the loopback while the speaker is fully silent. Fill ONLY real gaps:
            # when the audio received falls more than 0.15 s behind the wall clock, add the missing time as silence.
            # (Filling on every late packet made the agent's clock run ahead and put fake gaps inside speech.)
            # Ends when the phone call ends (watcher) -> the agent treats it as the owner hanging up.
            t0, sent = time.monotonic(), 0
            while not ended["v"]:
                if not is_live():
                    print("\nPhone call ended (owner hung up).", flush=True)
                    return
                try:
                    pcm = await asyncio.wait_for(q.get(), 0.05)
                except asyncio.TimeoutError:
                    behind = int((time.monotonic() - t0) * SR) - sent
                    if behind > int(0.15 * SR):
                        n = behind - int(0.05 * SR)
                        sent += n
                        yield b"\0" * (n * 2)
                    continue
                sent += len(pcm) // 2
                yield pcm

        async def send(pcm: bytes):
            nonlocal outbuf
            outbuf = np.concatenate([outbuf, up(pcm)])

        async def clear():
            nonlocal outbuf
            outbuf = np.zeros(0, np.float32)

        script = [] if a.script == "-" else [x.strip() for x in (a.script or CALL_SCRIPT).split("|") if x.strip()]
        folder = await run_call(chunks(), send, clear, ears, mouth, mode=f"SIM call via Phone Link (Bluetooth), {route}",
                                script=script, barge_in=not a.no_barge_in,
                                deal=getattr(a, "deal", None), later=getattr(a, "later", None),
                                meta={"door": "Phone Link loopback + VB-Cable",
                                      "trigger": "auto (call detector)" if live else "manual"})
    finally:
        ended["v"] = True
        await asyncio.sleep(0.5)
        for s in (s_in, s_out):
            s.stop_stream(); s.close()
    if folder:
        import wave
        with wave.open(str(folder / "line_raw.wav"), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(in_sr); w.writeframes(b"".join(raw))
        summary(folder)
    return folder


async def main(a):
    ears, mouth = Ears(), Mouth()
    if not await services_ok(ears, mouth):
        sys.exit("Ears/mouth services are not running: bash voice/start_services.sh")
    await prepare(ears, mouth)
    p, dev_in, dev_out, route = await pick_route(a)
    try:
        await one_call(a, p, dev_in, dev_out, route, ears, mouth)
    finally:
        p.terminate()
    print("\nAgent finished: hang up the phone.", flush=True)


def add_call_args(ap: argparse.ArgumentParser):
    ap.add_argument("--script", default="", help='lines to say, "|" separated ("-" = free talk)')
    ap.add_argument("--no-barge-in", action="store_true")
    ap.add_argument("--route", choices=["auto", "direct", "fallback"], default="fallback",
                    help="fallback = loopback + cable (default; works with Phone Link), "
                         "direct = phone hands-free devices (waits for the call), auto = try direct for 10 min first")


def setup_logs(path: str):
    logger.remove()
    logger.add(path, level="DEBUG", encoding="utf-8", rotation="5 MB", backtrace=True)
    logger.add(sys.stderr, level="INFO", format="<green>{time:HH:mm:ss}</green> {message}",
               filter=lambda r: r["name"].startswith("voice") or r["level"].no >= 30)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    add_call_args(ap)
    a = ap.parse_args()
    setup_logs("logs/sim_call_last.log")
    try:
        asyncio.run(main(a))
    except KeyboardInterrupt:
        pass
    except BaseException:
        logger.exception("test crashed")
        raise
