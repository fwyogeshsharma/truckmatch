"""Always-on SIM test: the agent picks up EVERY call on the phone linked in Phone Link, by itself.

    python -m voice.agent.sim_watch                 stays on: every call -> agent talks -> saves -> ready again
    python -m voice.agent.sim_watch --probe         only shows what the call detector sees (check it first)

How a call is noticed: during a call Phone Link opens the laptop microphone (CABLE Output). Windows lists that as an
"active audio session" of Phone Link. The watcher checks this twice a second:
    session becomes active  -> call connected -> agent waits for the owner's "हेलो" (or 3 s of silence) -> talks
    session stops           -> call ended (owner hung up, or we did) -> call saved -> wait for the next call
Ringtones and message sounds don't count: Phone Link only opens the microphone for a call.

Incoming calls need picking up: Samsung Phone app -> Settings -> Answering and ending calls -> "Answer automatically"
(works while the phone is connected to the laptop over Bluetooth). Outgoing calls: dial from Phone Link.
⚠ While this runs it answers EVERY call on that phone. TESTING ONLY (TRAI: ordinary SIMs used by bots get blocked).
One call at a time. Same files as every test: logs/calls/<date>/<call_id>/.  Log: logs/sim_watch_last.log
"""
import argparse
import asyncio
import json
import sys
import time
from pathlib import Path

import comtypes
import psutil
from loguru import logger
from pycaw.api.audiopolicy import IAudioSessionControl2, IAudioSessionManager2
from pycaw.api.mmdeviceapi import IMMDeviceEnumerator
from pycaw.constants import CLSID_MMDeviceEnumerator
from pycaw.pycaw import AudioUtilities

from voice.agent import sim_call
from voice.agent.clients import Ears, Mouth
from voice.agent.plivo_call import services_ok
from voice.agent.sim_call import print   # noqa: A004  (window + log file)

# Who opens the call mic: on this laptop the Windows Bluetooth call service (svchost.exe) does, not the Phone Link
# app (seen in a live call, 19 Dec 2026). Phone Link names kept in case another Windows version does it there.
PHONE_LINK = ("svchost", "phoneexperiencehost", "yourphone", "phonelink", "crossdevice")
ACTIVE = 1                                   # AudioSessionStateActive
CAPTURE, RENDER, ALL_ACTIVE_DEVICES = 1, 0, 1


def _sessions(flow: int):
    """[(device name, process name, active?)] for every app using a device of this direction."""
    out = []
    for d in _endpoints(flow):
        name = AudioUtilities.CreateDevice(d).FriendlyName
        mgr = d.Activate(IAudioSessionManager2._iid_, comtypes.CLSCTX_ALL, None).QueryInterface(IAudioSessionManager2)
        it = mgr.GetSessionEnumerator()
        for j in range(it.GetCount()):
            c = it.GetSession(j).QueryInterface(IAudioSessionControl2)
            pid = c.GetProcessId()
            try:
                proc = psutil.Process(pid).name() if pid else "system"
            except Exception:
                proc = f"pid {pid}"
            out.append((name, proc, c.GetState() == ACTIVE))
    return out


class CallDetector:
    """True while Phone Link has the microphone open (= a call is on). Small gaps are smoothed out."""

    def __init__(self, end_after: float = 2.0):
        self.end_after, self.on, self._last_seen = end_after, False, 0.0

    def mic_in_use(self) -> bool:
        # A real call uses both directions: the call service has the mic open AND is playing the owner's voice on
        # the speaker. Mic alone is not enough: at 14:17 on 19 Dec 2026 it was open for a minute with no call
        # audio, and the agent talked to nobody (call 20261219-6db16b).
        def phone(flow):
            return any(active and any(k in proc.lower() for k in PHONE_LINK) for _, proc, active in _sessions(flow))
        return phone(CAPTURE) and phone(RENDER)

    def poll(self) -> bool:
        if self.mic_in_use():
            self._last_seen, self.on = time.monotonic(), True
        elif self.on and time.monotonic() - self._last_seen > self.end_after:
            self.on = False
        return self.on


def check_setup():
    """Warn about the things that broke earlier calls."""
    caps = {AudioUtilities.CreateDevice(d).FriendlyName for d in _endpoints(CAPTURE)}
    mic = AudioUtilities.CreateDevice(_enum().GetDefaultAudioEndpoint(CAPTURE, 1)).FriendlyName
    if not mic.startswith("CABLE Output"):
        print(f"⚠ Default communications mic is '{mic}', not 'CABLE Output': the owner may not hear the agent.")
    others = [c for c in caps if not c.startswith("CABLE")]
    if others:
        print(f"⚠ Other microphones are switched on ({', '.join(others)}). If the owner can't hear the agent,\n"
              f"  disable them (docs/sim-call-test.md, A1) or pick CABLE Output as Phone Link's mic.")


def _enum():
    return comtypes.CoCreateInstance(CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, comtypes.CLSCTX_INPROC_SERVER)


def _endpoints(flow: int):
    coll = _enum().EnumAudioEndpoints(flow, ALL_ACTIVE_DEVICES)
    return [coll.Item(i) for i in range(coll.GetCount())]


CALL_LIST = Path("logs/calls/call_list.md")


def add_to_call_list(t_start: str, folder):
    """One line per call, newest last, so every call can be reviewed later (said vs heard is in its trace.md)."""
    if not CALL_LIST.exists():
        CALL_LIST.parent.mkdir(parents=True, exist_ok=True)
        CALL_LIST.write_text("# All always-on calls\n\n| Time | Call | Result | Owner turns | Heard (owner) | Report |\n"
                             "|---|---|---|---|---|---|\n", encoding="utf-8")
    if folder is None:
        row = f"| {t_start} | - | ended before anyone spoke | 0 | | |"
    elif isinstance(folder, str):
        row = f"| {t_start} | - | {folder} | | | logs/sim_watch_last.log |"
    else:
        try:
            d = json.loads((folder / "trace.json").read_text(encoding="utf-8"))
            result = (f"BOOKED Rs {d.get('price')}" if d.get("booked")
                      else str(d.get("call_result") or d.get("thread_state")))
            heard = " / ".join(t.get("heard", "") for t in d.get("turns", []))[:200].replace("|", " ")
            row = (f"| {t_start} | {folder.name} | {result} | {len(d.get('turns', []))} | {heard} | "
                   f"{(folder / 'trace.md').as_posix()} |")
        except Exception as e:
            row = f"| {t_start} | {folder.name} | trace unreadable ({type(e).__name__}) | | | {folder.as_posix()} |"
    with CALL_LIST.open("a", encoding="utf-8") as f:
        f.write(row + "\n")


async def probe():
    """Print every change in which apps use the speaker/microphone, to confirm the detector sees calls."""
    print("Probe: make a call now. Lines show which apps use audio. Ctrl+C to stop.\n")
    det, before = CallDetector(), None
    while True:
        now = sorted({f"{'MIC' if f == CAPTURE else 'SPK'} {dev} <- {proc}{' (active)' if act else ''}"
                      for f in (CAPTURE, RENDER) for dev, proc, act in _sessions(f) if proc != "system"})
        if now != before:
            print(time.strftime("%H:%M:%S"), "| call detected:", "YES" if det.mic_in_use() else "no")
            for line in now or ["(no app is using audio)"]:
                print("    ", line)
            before = now
        await asyncio.sleep(0.5)


async def watch(a):
    ears, mouth = Ears(), Mouth()
    if not await services_ok(ears, mouth):
        sys.exit("Ears/mouth services are not running: bash voice/start_services.sh")
    check_setup()
    await sim_call.prepare(ears, mouth)
    det, n = CallDetector(), 0
    while a.max_calls == 0 or n < a.max_calls:
        print("\n" + "=" * 60 + f"\nREADY: waiting for a call (calls so far: {n}). Ctrl+C or close the window to stop.\n"
              "⚠ Every call on the linked phone will be answered by the agent.", flush=True)
        while not det.poll():
            await asyncio.sleep(0.5)
        n += 1
        print(f"\n📞 Call {n} connected (Phone Link opened the mic).", flush=True)
        stop = {"poll": True}

        async def keep_polling():                  # the detector is read by the call every few ms: keep it fresh
            while stop["poll"]:
                det.poll()
                await asyncio.sleep(0.5)
        poller = asyncio.create_task(keep_polling())
        p, dev_in, dev_out, route = await sim_call.pick_route(a)
        folder, t_start = None, time.strftime("%Y-%m-%d %H:%M:%S")
        try:
            folder = await sim_call.one_call(a, p, dev_in, dev_out, route, ears, mouth,
                                             live=lambda: det.on, start_after=a.start_after)
        except Exception as e:
            logger.exception(f"call {n} failed; the watcher carries on")
            folder = f"CRASH: {type(e).__name__}: {str(e)[:80]}"
        finally:
            p.terminate()
        if det.on:
            print("Agent finished: waiting for the phone call to end (hang up)...", flush=True)
            while det.on:
                await asyncio.sleep(0.5)
        stop["poll"] = False
        await poller
        add_to_call_list(t_start, folder)
        print(f"Call {n} over. Added to {CALL_LIST}", flush=True)
    print(f"Done: {n} calls.", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sim_call.add_call_args(ap)
    ap.set_defaults(script="-")                     # free talk: real owners don't read a script
    ap.add_argument("--start-after", type=float, default=3.0,
                    help="start if the line stays fully quiet this long after connecting (0 = only on 'hello')")
    ap.add_argument("--max-calls", type=int, default=0, help="stop after this many calls (0 = never)")
    ap.add_argument("--probe", action="store_true", help="only show what the call detector sees")
    a = ap.parse_args()
    sim_call.setup_logs("logs/sim_watch_last.log")
    try:
        asyncio.run(probe() if a.probe else watch(a))
    except KeyboardInterrupt:
        pass
    except BaseException:
        logger.exception("watcher crashed")
        raise
