"""Dial only the number asked for with `call <number>` in the app chat (Windows + Phone Link).

    powershell -ExecutionPolicy Bypass -File voice\\run_dial_watch.ps1 --backend http://<server ip>:8010

The listener waits for a request. Each request opens its own "TruckMatch ALWAYS-ON agent" window, which opens the
number in Phone Link, presses Call, talks, hangs up and closes. `call all` does this for one number after another
and stops as soon as an owner accepts the load. Without a request nothing is answered,
so don't run sim_watch at the same time.
Note: the call detector can't see who is on the line. An incoming call that arrives while a request is waiting
to connect would be taken for it.
"""
import argparse
import asyncio
import ctypes
import json
import os
import subprocess
import sys
import time

import httpx
from loguru import logger

from truckmatch.calls import build_deal
from voice.agent import phone_link, sim_call
from voice.agent.clients import Ears, Mouth
from voice.agent.plivo_call import services_ok
from voice.agent.sim_call import print   # noqa: A004  (window + log file)
from voice.agent.sim_watch import CallDetector, add_to_call_list, check_setup

CONNECT_SECS = 90
DIAL_GRACE_SECS = 5             # Phone Link needs a moment to show the call it is dialling
END_AGAIN_SECS = 3
LINE_FREE_SECS = 20             # after the agent has finished: keep pressing End this long
WINDOW_SECS = 600               # an agent window older than this is stuck: close it, or no further number is called


async def line_free(det: CallDetector) -> bool:
    """End whatever call is still on. True once the phone line is really free: only then may the next number go."""
    t0 = pressed = time.monotonic()
    await asyncio.to_thread(phone_link.hang_up_if_on)
    while time.monotonic() - t0 < LINE_FREE_SECS:
        if not det.poll() and not await asyncio.to_thread(phone_link.in_call):
            return True
        if time.monotonic() - pressed > END_AGAIN_SECS:
            pressed = time.monotonic()
            await asyncio.to_thread(phone_link.hang_up_if_on)
        await asyncio.sleep(0.5)
    return False


async def report_result(backend: str, body: dict) -> bool:
    """Tell the backend how the call ended. Tried again: a lost "accepted" would let it call the next owner."""
    for wait in (0, 2, 5, 10):
        await asyncio.sleep(wait)
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                (await c.post(backend.rstrip("/") + "/call/result", json=body)).raise_for_status()
            return True
        except httpx.HTTPError as e:
            logger.warning(f"could not report the result: {e!r}")
    return False


async def handle(a, number: str, ears: Ears, mouth: Mouth) -> dict:
    """Dials, runs the call, hangs up. Returns what to report to the backend."""
    det = CallDetector()
    if (det.poll() or await asyncio.to_thread(phone_link.in_call)) and not await line_free(det):
        print("Another call is still on: this number was not called.", flush=True)      # never talk on a wrong call
        return {"result": "not called, the phone was still on another call"}
    print(f"\nCall requested: {number}. Dialling in Phone Link...", flush=True)
    dialled = await asyncio.to_thread(phone_link.dial, number)
    if not dialled:
        print(f"Could not press Call automatically: press it yourself (only {number}).", flush=True)
    det, t0 = CallDetector(), time.monotonic()                   # a fresh one: only this call counts
    while not det.poll():
        if time.monotonic() - t0 > CONNECT_SECS:
            print(f"No call within {CONNECT_SECS} s: request dropped.", flush=True)
            if dialled:
                await line_free(det)                             # never leave it ringing under the next number
            return {"result": "call did not connect"}
        if dialled and time.monotonic() - t0 > DIAL_GRACE_SECS and not await asyncio.to_thread(phone_link.in_call):
            print("Call ended before it was answered.", flush=True)
            return {"result": "not answered"}
        await asyncio.sleep(0.5)

    async def keep_polling():
        while True:
            det.poll()
            await asyncio.sleep(0.5)
    poller = asyncio.create_task(keep_polling())
    p, dev_in, dev_out, route = await sim_call.pick_route(a)
    folder, t_start = None, time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        folder = await sim_call.one_call(a, p, dev_in, dev_out, route, ears, mouth,
                                         live=lambda: det.on, start_after=a.start_after)
    except Exception as e:
        logger.exception("call failed")
        folder = f"CRASH: {type(e).__name__}: {str(e)[:80]}"
    finally:
        p.terminate()
        poller.cancel()
        if not await line_free(det):                             # also after a crash
            print("Could not end the call: hang up the phone.", flush=True)
    add_to_call_list(t_start, folder)
    if folder is None:
        return {"result": "no answer"}
    if isinstance(folder, str):
        return {"result": "call failed"}
    d = json.loads((folder / "trace.json").read_text(encoding="utf-8"))
    result = d.get("call_result") or d.get("thread_state") or "ended"
    return {"result": "hung up before deciding" if result == "open" else str(result),
            "booked": bool(d.get("booked")), "price": d.get("price")}


async def agent_window(a):
    """Runs inside the popped-up window: one requested number, one call."""
    ctypes.windll.kernel32.SetConsoleTitleW(f"TruckMatch ALWAYS-ON agent - call {a.number}")
    report = {"result": "call failed"}
    try:
        request = json.loads(a.request)
        a.deal = (build_deal(request["load"], a.number, request.get("name", ""), request.get("truck_no", ""))
                  if request.get("load") else None)
        ears, mouth = Ears(), Mouth()
        if not await services_ok(ears, mouth):
            print("Ears/mouth services are not running: bash voice/start_services.sh", flush=True)
            return
        check_setup()
        await sim_call.prepare(ears, mouth, a.deal)
        report = await handle(a, a.number, ears, mouth)
    finally:
        await report_result(a.backend, {"number": a.number, **report})
        print(f"Result: {report['result']}. This window closes in 10 s.", flush=True)
        await asyncio.sleep(10)


def open_agent_window(a, request: dict) -> subprocess.Popen:
    cmd = [sys.executable, "-X", "utf8", "-m", "voice.agent.dial_watch", "--number", request["number"],
           "--request", json.dumps(request), "--backend", a.backend,
           "--route", a.route, "--start-after", str(a.start_after), f"--script={a.script}"]
    if a.no_barge_in:
        cmd.append("--no-barge-in")
    return subprocess.Popen(cmd, creationflags=subprocess.CREATE_NEW_CONSOLE)


async def listen(a):
    ctypes.windll.kernel32.SetConsoleTitleW("TruckMatch call listener")
    if not await services_ok(Ears(), Mouth()):
        raise SystemExit("Ears/mouth services are not running: bash voice/start_services.sh")
    url = a.backend.rstrip("/") + "/call/next"
    window, opened = None, 0.0
    async with httpx.AsyncClient(timeout=10) as c:
        (await c.get(url)).raise_for_status()             # wrong address: fail now; also drops a stale request
        print(f"READY: type  call <number>  in the app chat. Listening to {a.backend}", flush=True)
        while True:
            await asyncio.sleep(2)
            if window and window.poll() is None:          # one call at a time: the next number waits
                if time.monotonic() - opened > WINDOW_SECS:
                    logger.warning("agent window is stuck: closing it")
                    window.kill()
                continue
            try:
                request = (await c.get(url)).json()
            except (httpx.HTTPError, ValueError) as e:
                logger.warning(f"backend not reachable: {e}")
                continue
            if request.get("number"):
                print(f"Call requested: {request['number']}. Opening the agent window.", flush=True)
                window, opened = open_agent_window(a, request), time.monotonic()


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sim_call.add_call_args(ap)
    ap.set_defaults(script="-")
    ap.add_argument("--start-after", type=float, default=8.0)   # longer than the gaps between rings
    ap.add_argument("--backend", default=os.environ.get("TRUCKMATCH_BACKEND", "http://127.0.0.1:8010"))
    ap.add_argument("--number", help=argparse.SUPPRESS)          # set by the listener for the window it opens
    ap.add_argument("--request", default="{}", help=argparse.SUPPRESS)
    a = ap.parse_args()
    sim_call.setup_logs("logs/dial_watch_last.log")
    try:
        asyncio.run(agent_window(a) if a.number else listen(a))
    except KeyboardInterrupt:
        pass
