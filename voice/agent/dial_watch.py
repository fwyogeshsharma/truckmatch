"""Dial only the number asked for with `call <number>` in the app chat (Windows + Phone Link).

    powershell -ExecutionPolicy Bypass -File voice\\run_dial_watch.ps1 --backend http://<server ip>:8010

The listener waits for a request. Each request opens its own "TruckMatch ALWAYS-ON agent" window, which opens the
number in Phone Link, presses Call, talks and hangs up. Several numbers are called one after another in that window,
5 s after the previous call ended, until an owner accepts the load. Without a request nothing is answered,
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
from pathlib import Path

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
WINDOW_SECS = 600               # one call longer than this is stuck: end it, or no further number is called
NEXT_CALL_SECS = 5              # from the end of one call to dialling the next number
IDLE_CLOSE_SECS = 10            # no further number: the agent window closes after this
ALIVE = Path("logs/dial_window.alive")      # touched at every call: tells the listener the window is not stuck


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
            async with httpx.AsyncClient(timeout=30) as c:
                (await c.post(backend.rstrip("/") + "/call/result", json=body)).raise_for_status()
            return True
        except httpx.HTTPError as e:
            logger.warning(f"could not report the result: {e!r}")
    keep_unsent(body)                                    # the conversation is not lost: it is sent when the server is back
    return False


UNSENT = Path("logs") / "unsent_reports"


def keep_unsent(body: dict) -> None:
    try:
        UNSENT.mkdir(parents=True, exist_ok=True)
        (UNSENT / f"{int(time.time())}_{str(body.get('number', ''))[-10:]}.json").write_text(
            json.dumps(body, ensure_ascii=False, default=str), encoding="utf-8")
    except OSError as e:
        logger.warning(f"could not keep the report: {e!r}")


async def send_unsent(backend: str) -> None:
    """Reports that could not be sent earlier (the server was off): sent now, marked late, then removed."""
    for f in sorted(UNSENT.glob("*.json")) if UNSENT.exists() else []:
        try:
            body = {**json.loads(f.read_text(encoding="utf-8")), "late": True}
            async with httpx.AsyncClient(timeout=30) as c:
                (await c.post(backend.rstrip("/") + "/call/result", json=body)).raise_for_status()
            f.unlink()
            logger.info(f"sent the saved report {f.name}")
        except (httpx.HTTPError, ValueError, OSError):
            return                                       # server still not there: try again later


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
        a.over = min(getattr(det, "_last_seen", 0) or time.monotonic(), time.monotonic())     # line went quiet
        if det.on:                                               # still on: it ends when End is pressed, just below
            a.over = time.monotonic()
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
            "booked": bool(d.get("booked")), "price": d.get("price"), "big_truck": d.get("big_truck") or 0,
            "asked": d.get("owner_last_ask"),                    # his own price, when he named one (not agreed)
            "noisy": bool(d.get("noisy")), "ignored_quiet_turns": int(d.get("ignored_quiet_turns") or 0),
            "duration_secs": d.get("duration_secs"), "call_id": str(d.get("call_id") or ""),
            "place": d.get("place") or "", "place_said": d.get("place_said") or "",       # the check-in call: where he said he is
            "turns": _turns(d), "trace": _trace(d)}


def _turns(d: dict) -> list[dict]:
    """Every line of the call in order: the owner's words (with what was understood from them) and the agent's (with why)."""
    owner_turns = iter(d.get("turns", []))
    out = []
    for e in d.get("events", []):
        if e.get("who") not in ("owner", "agent") or not e.get("text"):
            continue
        t = {"who": e["who"], "text": e["text"], "t": e.get("t")}
        if e["who"] == "agent" and e.get("why"):
            t["why"] = e["why"]
        if e["who"] == "owner":
            turn = next(owner_turns, None) or {}
            t["meta"] = {k: turn[k] for k in ("understood", "owner_said", "state_after") if turn.get(k) is not None}
        out.append(t)
    return out


def _trace(d: dict) -> dict:
    """The whole trace.json to keep (the audio files stay on the laptop; their names are in it)."""
    return d


async def one_number(a, request: dict, ears: Ears, mouth: Mouth):
    """Calls one number and tells the backend how it went. a.over = when that call ended."""
    number, report = request["number"], {"result": "call failed"}
    ctypes.windll.kernel32.SetConsoleTitleW(f"TruckMatch ALWAYS-ON agent - call {number}")
    a.over = None
    ALIVE.touch()
    try:
        a.deal = (build_deal(request["load"], number, request.get("name", ""), request.get("truck_no", ""),
                           request.get("stage", "call"), (request.get("owner_cap") or {}).get("amount"),
                           request.get("agent"))
                  if request.get("load") else None)
        if a.deal and getattr(a.deal[0], "second_call", None) is not None and request.get("price"):
            a.deal[0].second_call["price"] = request["price"]      # the rate agreed on the first call: told if he asks
        await sim_call.prepare(ears, mouth, a.deal)
        if a.dial_at:
            await asyncio.sleep(max(0.0, a.dial_at - time.monotonic()))
        report = await asyncio.wait_for(handle(a, number, ears, mouth), WINDOW_SECS)
    except Exception as e:                                       # this number failed: the others are still called
        logger.exception(f"call failed: {e!r}")
    a.over = a.over or time.monotonic()
    if isinstance(report.get("trace"), dict):             # the load and stage go with the conversation, so a late report can be filed
        report["trace"] = {**report["trace"], "load": request.get("load"), "stage": request.get("stage", "call")}
    await report_result(a.backend, {"number": number, **report})
    print(f"Result: {report['result']}.", flush=True)


async def next_request(a) -> dict | None:
    """The next number to call, or None when none comes for a while. Asked shortly before it is dialled, so that
    "call stop" still works between two calls."""
    a.dial_at = a.over + NEXT_CALL_SECS
    await asyncio.sleep(max(0.0, a.dial_at - 2 - time.monotonic()))
    end = time.monotonic() + IDLE_CLOSE_SECS
    async with httpx.AsyncClient(timeout=5) as c:
        while time.monotonic() < end:
            try:
                request = (await c.get(a.backend.rstrip("/") + "/call/next")).json()
                if request.get("number"):
                    return request
            except (httpx.HTTPError, ValueError) as e:
                logger.warning(f"backend not reachable: {e!r}")
            await asyncio.sleep(1)
    return None


async def agent_window(a):
    """Runs inside the popped-up window: calls the requested number, then the waiting ones, one after another."""
    ears, mouth = Ears(), Mouth()
    if not await services_ok(ears, mouth):
        print("Ears/mouth services are not running: bash voice/start_services.sh", flush=True)
        await report_result(a.backend, {"number": a.number, "result": "call failed"})
        await asyncio.sleep(IDLE_CLOSE_SECS)
        return
    check_setup()
    request, reports, a.dial_at = {**json.loads(a.request), "number": a.number}, [], None
    while request:
        a.later = []
        await one_number(a, request, ears, mouth)
        reports += [asyncio.create_task(x) for x in a.later]     # the slow call report: written during the next call
        request = await next_request(a)
        if request:
            print(f"Next number: {request['number']}", flush=True)
    print("No more numbers. This window closes.", flush=True)
    await asyncio.gather(*reports, return_exceptions=True)


def close_window(window: subprocess.Popen):
    import psutil                                                # .venv python.exe only starts the real python
    for x in psutil.Process(window.pid).children(recursive=True):
        x.kill()
    window.kill()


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
        while True:                                       # also drops a stale request
            try:
                (await c.get(url)).raise_for_status()
                break
            except httpx.HTTPStatusError:
                raise                                     # it answers, but not as the backend: wrong address
            except httpx.HTTPError as e:                  # not reachable yet (Wi-Fi, the Mac asleep): keep trying
                logger.warning(f"backend not reachable at {a.backend} ({type(e).__name__}): trying again")
                await asyncio.sleep(5)
        print(f"READY: type  call <number>  in the app chat. Listening to {a.backend}", flush=True)
        while True:
            await asyncio.sleep(2)
            if window and window.poll() is None:          # one call at a time: the next number waits
                if time.time() - ALIVE.stat().st_mtime > WINDOW_SECS + 60:
                    logger.warning("agent window is stuck: closing it")
                    close_window(window)
                continue
            try:
                request = (await c.get(url)).json()
            except (httpx.HTTPError, ValueError) as e:
                logger.warning(f"backend not reachable: {e}")
                continue
            await send_unsent(a.backend)                  # earlier calls whose report could not be sent
            if request.get("number"):
                print(f"Call requested: {request['number']}. Opening the agent window.", flush=True)
                ALIVE.touch()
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
