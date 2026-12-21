"""Dial only the number asked for with `call <number>` in the app chat (Windows + Phone Link).

    python -m voice.agent.dial_watch --backend http://<server ip>:8010

Waits for a request, opens that number in Phone Link (you press Call), runs the agent on that one call, then
waits again. Without a request it answers nothing, so don't run sim_watch at the same time.
Note: the call detector can't see who is on the line. An incoming call that arrives while a request is waiting
to connect would be taken for it.
"""
import argparse
import asyncio
import os
import time

import httpx
from loguru import logger

from voice.agent import sim_call
from voice.agent.clients import Ears, Mouth
from voice.agent.plivo_call import services_ok
from voice.agent.sim_call import print   # noqa: A004  (window + log file)
from voice.agent.sim_watch import CallDetector, add_to_call_list, check_setup

CONNECT_SECS = 90


async def handle(a, number: str, ears: Ears, mouth: Mouth):
    print(f"\nCall requested: {number}. Press Call in Phone Link (dial only this number).", flush=True)
    os.startfile(f"tel:{number}")
    det, t0 = CallDetector(), time.monotonic()
    while not det.poll():
        if time.monotonic() - t0 > CONNECT_SECS:
            print(f"No call within {CONNECT_SECS} s: request dropped.", flush=True)
            return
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
        if det.on:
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


async def watch(a):
    ears, mouth = Ears(), Mouth()
    if not await services_ok(ears, mouth):
        raise SystemExit("Ears/mouth services are not running: bash voice/start_services.sh")
    check_setup()
    await sim_call.prepare(ears, mouth)
    url = a.backend.rstrip("/") + "/call/next"
    async with httpx.AsyncClient(timeout=10) as c:
        (await c.get(url)).raise_for_status()             # wrong address: fail now; also drops a stale request
        print(f"READY: type  call <number>  in the app chat. Listening to {a.backend}", flush=True)
        while True:
            await asyncio.sleep(2)
            try:
                number = (await c.get(url)).json().get("number")
            except (httpx.HTTPError, ValueError) as e:
                logger.warning(f"backend not reachable: {e}")
                continue
            if number:
                await handle(a, number, ears, mouth)
                print("READY for the next request.", flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sim_call.add_call_args(ap)
    ap.set_defaults(script="-")
    ap.add_argument("--start-after", type=float, default=3.0)
    ap.add_argument("--backend", default=os.environ.get("TRUCKMATCH_BACKEND", "http://127.0.0.1:8010"))
    a = ap.parse_args()
    sim_call.setup_logs("logs/dial_watch_last.log")
    try:
        asyncio.run(watch(a))
    except KeyboardInterrupt:
        pass
