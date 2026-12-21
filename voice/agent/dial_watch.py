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


async def handle(a, number: str, ears: Ears, mouth: Mouth) -> dict:
    """Dials, runs the call, hangs up. Returns what to report to the backend."""
    print(f"\nCall requested: {number}. Dialling in Phone Link...", flush=True)
    if not await asyncio.to_thread(phone_link.dial, number):
        print(f"Could not press Call automatically: press it yourself (only {number}).", flush=True)
    det, t0 = CallDetector(), time.monotonic()
    while not det.poll():
        if time.monotonic() - t0 > CONNECT_SECS:
            print(f"No call within {CONNECT_SECS} s: request dropped.", flush=True)
            return {"result": "call did not connect"}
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
        if det.on and not phone_link.hang_up():
            print("Agent finished: hang up the phone.", flush=True)
        while det.on:
            await asyncio.sleep(0.5)
    except Exception as e:
        logger.exception("call failed")
        folder = f"CRASH: {type(e).__name__}: {str(e)[:80]}"
    finally:
        p.terminate()
        poller.cancel()
    add_to_call_list(t_start, folder)
    if folder is None:
        return {"result": "no answer"}
    if isinstance(folder, str):
        return {"result": "call failed"}
    d = json.loads((folder / "trace.json").read_text(encoding="utf-8"))
    return {"result": str(d.get("call_result") or d.get("thread_state") or "ended"),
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
        try:
            httpx.post(a.backend.rstrip("/") + "/call/result", json={"number": a.number, **report}, timeout=10)
        except httpx.HTTPError as e:
            logger.warning(f"could not report the result: {e}")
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
    window = None
    async with httpx.AsyncClient(timeout=10) as c:
        (await c.get(url)).raise_for_status()             # wrong address: fail now; also drops a stale request
        print(f"READY: type  call <number>  in the app chat. Listening to {a.backend}", flush=True)
        while True:
            await asyncio.sleep(2)
            if window and window.poll() is None:          # one call at a time: a new request waits (up to 2 min)
                continue
            try:
                request = (await c.get(url)).json()
            except (httpx.HTTPError, ValueError) as e:
                logger.warning(f"backend not reachable: {e}")
                continue
            if request.get("number"):
                print(f"Call requested: {request['number']}. Opening the agent window.", flush=True)
                window = open_agent_window(a, request)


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
