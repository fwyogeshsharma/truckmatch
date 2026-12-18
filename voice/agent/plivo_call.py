"""Test calls through Plivo + Linphone: the same path as live calls (Plivo Audio Streaming over WebSocket).

    python -m voice.agent.plivo_call setup            once: makes the Plivo app + a SIP login for Linphone (.env)
    python -m voice.agent.plivo_call fake             automatic test: a fake Plivo caller with a scripted owner
                                                      voice goes through the real tunnel and the real agent
    python -m voice.agent.plivo_call call --script "नहीं|सत्तर हज़ार लगेगा|ठीक है|हाँ पक्का"
                                                      the agent CALLS YOUR LINPHONE through Plivo; read the lines shown
    python -m voice.agent.plivo_call wait [--script ...]   or: you call from Linphone (dial any number, e.g. 1)

How it fits together:
    Linphone (SIP login on phone.plivo.com) <-> Plivo <-> Cloudflare quick tunnel (free, no account)
        <-> this laptop: POST /answer returns <Stream> XML, WS /ws carries 8 kHz mu-law audio both ways
        <-> voice.agent.call.run_call (turn-taking, ears, coordinator, mouth, call tracker)
One call at a time (decided 17 Dec 2026). Everything is saved in logs/calls/<date>/<call_id>/.
Needs the ears and mouth services running: bash voice/start_services.sh  (MOUTH_ENGINE=tiny on this laptop).
"""
import argparse
import asyncio
import base64
import json
import re
import secrets
import shutil
import string
import sys
import time
import uuid
from pathlib import Path

import httpx
import numpy as np
import uvicorn
from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from loguru import logger
from pipecat.audio import g711

from voice import call_settings as cfg
from voice.agent.call import run_call
from voice.agent.clients import Ears, Mouth

ROOT = Path(__file__).resolve().parents[2]
ENV = ROOT / ".env"
CLOUDFLARED = ROOT / "voice" / "tools" / "cloudflared.exe"
PORT = 8765
SR = 8000
DEFAULT_SCRIPT = "नहीं|सत्तर… हज़ार लगेगा|बहत्तर हज़ार से कम नहीं होगा|ठीक है|हाँ पक्का"
CALL_SCRIPT = ("नहीं~nahin|सत्तर हज़ार लगेगा~sattar hazaar lagega|बहत्तर हज़ार से कम नहीं होगा~bahattar hazaar se kam nahin hoga"
               "|ठीक है~theek hai|हाँ पक्का~haan pakka")


# ------------------------------------------------------------------ .env (never printed)
def env_read() -> dict:
    out = {}
    if ENV.exists():
        for line in ENV.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def env_write(updates: dict):
    lines = ENV.read_text(encoding="utf-8").splitlines() if ENV.exists() else []
    done = set()
    for i, line in enumerate(lines):
        k = line.split("=", 1)[0].strip()
        if k in updates:
            lines[i] = f"{k}={updates[k]}"
            done.add(k)
    lines += [f"{k}={v}" for k, v in updates.items() if k not in done]
    ENV.write_text("\n".join(lines) + "\n", encoding="utf-8")


class PlivoAPI:
    def __init__(self):
        e = env_read()
        self.id, tok = e.get("PLIVO_AUTH_ID", ""), e.get("PLIVO_AUTH_TOKEN", "")
        if not self.id or not tok:
            sys.exit("PLIVO_AUTH_ID / PLIVO_AUTH_TOKEN missing in .env")
        self.http = httpx.Client(base_url=f"https://api.plivo.com/v1/Account/{self.id}/", auth=(self.id, tok),
                                 timeout=30)

    def post(self, path, data):
        r = self.http.post(path, json=data)
        if r.status_code >= 300:
            raise RuntimeError(f"Plivo {path}: HTTP {r.status_code} {r.text[:300]}")
        return r.json() if r.content else {}

    def get(self, path):
        r = self.http.get(path)
        return r.json() if r.status_code < 300 else None

    def hang_up(self, call_uuid: str):
        r = self.http.delete(f"Call/{call_uuid}/")
        logger.info(f"hang up via Plivo: HTTP {r.status_code}")


# ------------------------------------------------------------------ setup: Plivo app + SIP login for Linphone
def setup():
    api, e = PlivoAPI(), env_read()
    app_id = e.get("PLIVO_APP_ID")
    if not app_id or not api.get(f"Application/{app_id}/"):
        app_id = api.post("Application/", {"app_name": "truckmatch-voice-test",
                                           "answer_url": "https://example.com/answer", "answer_method": "POST"})["app_id"]
        env_write({"PLIVO_APP_ID": app_id})
        print("Plivo application created.")
    else:
        print("Plivo application already exists.")
    e = env_read()
    if not e.get("PLIVO_ENDPOINT_ID") or not api.get(f"Endpoint/{e['PLIVO_ENDPOINT_ID']}/"):
        pw = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(16))
        r = api.post("Endpoint/", {"username": "truckmatch", "password": pw, "alias": "TruckMatch-test-phone",
                                   "app_id": app_id})
        env_write({"PLIVO_ENDPOINT_ID": r["endpoint_id"], "PLIVO_SIP_USERNAME": r["username"],
                   "PLIVO_SIP_PASSWORD": pw})
        print("Plivo SIP login for Linphone created.")
    else:
        print("Plivo SIP login already exists.")
    e = env_read()
    print(f"\nLinphone account:\n  Username : {e['PLIVO_SIP_USERNAME']}\n  Password : (in .env, PLIVO_SIP_PASSWORD)\n"
          f"  Domain   : phone.plivo.com\n  Transport: UDP (try TCP if it does not register)")


# ------------------------------------------------------------------ free tunnel
async def start_tunnel() -> tuple[asyncio.subprocess.Process, str]:
    if not CLOUDFLARED.exists():
        sys.exit(f"cloudflared missing: {CLOUDFLARED}")
    proc = await asyncio.create_subprocess_exec(str(CLOUDFLARED), "tunnel", "--no-autoupdate", "--url",
                                                f"http://127.0.0.1:{PORT}", stdout=asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.PIPE)
    host = None
    t0 = time.time()
    while time.time() - t0 < 60 and host is None:
        line = (await proc.stderr.readline()).decode(errors="replace")
        m = re.search(r"https://([a-z0-9-]+\.trycloudflare\.com)", line)
        if m:
            host = m.group(1)

    async def drain():
        while await proc.stderr.readline():
            pass
    asyncio.get_running_loop().create_task(drain())
    if not host:
        proc.kill()
        sys.exit("tunnel did not start")
    async with httpx.AsyncClient(timeout=5) as c:          # wait until the new address works
        for _ in range(40):
            try:
                if (await c.get(f"https://{host}/health")).status_code == 200:
                    break
            except Exception:
                pass
            await asyncio.sleep(1.5)
    return proc, host


# ------------------------------------------------------------------ the web server Plivo talks to
def make_app(state: dict) -> FastAPI:
    app = FastAPI()

    @app.get("/health")
    async def health():
        return {"ok": True}

    @app.api_route("/answer", methods=["GET", "POST"])
    async def answer(request: Request):
        host = state["host"]
        xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<Response>\n'
               f'  <Stream bidirectional="true" keepCallAlive="true" contentType="audio/x-mulaw;rate=8000">'
               f'wss://{host}/ws</Stream>\n</Response>')
        logger.info("Plivo asked how to answer: streaming audio to the agent")
        return Response(xml, media_type="application/xml")

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        await sock.accept()
        if state["busy"]:                                 # one call at a time
            logger.warning("second call refused: one call at a time")
            await sock.close()
            return
        state["busy"] = True
        stream = {"id": None, "call": None}

        async def chunks():
            try:
                while True:
                    msg = json.loads(await sock.receive_text())
                    ev = msg.get("event")
                    if ev == "start":
                        stream["id"], stream["call"] = msg["start"].get("streamId"), msg["start"].get("callId")
                        logger.info("Plivo audio stream started")
                    elif ev == "media":
                        p = msg.get("media", {}).get("payload")
                        if p:
                            yield g711.ulaw_to_pcm(base64.b64decode(p))
                    elif ev == "stop":
                        return
            except WebSocketDisconnect:
                return

        async def send(pcm: bytes):
            await sock.send_text(json.dumps({"event": "playAudio", "media": {
                "contentType": "audio/x-mulaw", "sampleRate": SR,
                "payload": base64.b64encode(g711.pcm_to_ulaw(pcm)).decode()}}))

        async def clear():
            if stream["id"]:
                await sock.send_text(json.dumps({"event": "clearAudio", "streamId": stream["id"]}))

        try:
            folder = await run_call(chunks(), send, clear, state["ears"], state["mouth"], mode=state["mode"],
                                    script=state["script"], meta={"door": "plivo audio stream", "fake": state["fake"]},
                                    lead_secs=0.2)
            state["folders"].append(folder)
        except Exception as e:
            logger.exception(f"call failed: {e}")
        finally:
            if stream["call"] and not state["fake"]:
                try:
                    await asyncio.to_thread(state["api"].hang_up, stream["call"])
                except Exception as e:
                    logger.warning(f"hang up failed: {e}")
            try:
                await sock.close()
            except Exception:
                pass
            state["busy"] = False
            state["calls_done"].set()
            print("\nReady for the next call.", flush=True)

    return app


# ------------------------------------------------------------------ fake Plivo caller (automatic test)
async def fake_caller(host: str, lines: list[str], mouth: Mouth):
    """Behaves like Plivo + a truck owner: streams mu-law every 20 ms, and after the agent has spoken and gone quiet
    for 1 s, says its next line (male voice from the mouth service, '…' = 1 s pause)."""
    import websockets
    audio = []
    for line in lines:
        pcm = b""
        for i, part in enumerate(line.split("…")):
            if i:
                pcm += b"\0" * SR * 2                    # 1 s pause
            if part.strip():
                a, _ = await mouth.say(part.strip(), SR, voice="male")
                x = np.frombuffer(a, np.int16)
                loud = np.flatnonzero(np.abs(x) > 300)
                pcm += x[loud[0]:loud[-1] + 1].tobytes() if len(loud) else a
        audio.append(pcm)
    async with websockets.connect(f"wss://{host}/ws", max_size=None) as ws:
        await ws.send(json.dumps({"event": "start", "start": {"callId": str(uuid.uuid4()), "streamId": str(uuid.uuid4()),
                                                              "tracks": ["inbound"]}}))
        st = {"last_agent": 0.0, "agent_spoke": False, "queue": bytearray(), "closed": False}

        async def recv():
            try:
                async for m in ws:
                    if json.loads(m).get("event") == "playAudio":
                        st["last_agent"], st["agent_spoke"] = time.time(), True
            except Exception:
                pass
            st["closed"] = True

        async def pump():                                  # like Plivo: a packet every 20 ms, silence when quiet
            nxt = time.monotonic()
            while not st["closed"]:
                n = 320
                pcm = bytes(st["queue"][:n]); del st["queue"][:n]
                pcm += b"\0" * (n - len(pcm))
                try:
                    await ws.send(json.dumps({"event": "media", "media": {
                        "track": "inbound", "payload": base64.b64encode(g711.pcm_to_ulaw(pcm)).decode()}}))
                except Exception:
                    break
                nxt += 0.02
                await asyncio.sleep(max(0, nxt - time.monotonic()))

        tasks = [asyncio.create_task(recv()), asyncio.create_task(pump())]
        for i, pcm in enumerate(audio):
            while not st["closed"] and not (st["agent_spoke"] and time.time() - st["last_agent"] > 1.0):
                await asyncio.sleep(0.05)
            if st["closed"]:
                break
            print(f"   fake owner says line {i + 1}: {lines[i]}", flush=True)
            st["agent_spoke"] = False
            st["queue"] += pcm
            while st["queue"] and not st["closed"]:
                await asyncio.sleep(0.05)
        t0 = time.time()
        while not st["closed"] and time.time() - t0 < 60:  # wait for the agent to finish and hang up
            await asyncio.sleep(0.2)
        if not st["closed"]:
            await ws.send(json.dumps({"event": "stop"}))
        for t in tasks:
            t.cancel()


# ------------------------------------------------------------------ main
async def services_ok(ears: Ears, mouth: Mouth) -> bool:
    async with httpx.AsyncClient(timeout=5) as c:
        try:
            return all([(await c.get(f"{u}/health")).status_code == 200 for u in (cfg.EARS_URL, cfg.MOUTH_URL)])
        except Exception:
            return False


def summary(folder: Path):
    d = json.loads((folder / "trace.json").read_text(encoding="utf-8"))
    print("\n================ SAID vs HEARD")
    for t in d["turns"]:
        ok = {True: "OK  ", False: "DIFF", None: "    "}[t.get("heard_matches_said")]
        print(f"  {ok} turn {t['n']}: said  : {t.get('owner_said') or '(free talk)'}\n"
              f"                 heard : {t['heard']}\n                 your voice: {folder / t.get('audio', '')}")
    print(f"\n  Result: {'BOOKED at Rs ' + str(d.get('price')) if d.get('booked') else d.get('thread_state')}\n  Full call: {folder / 'call.wav'}\n"
          f"  Report   : {folder / 'trace.md'}")


async def main(a):
    ears, mouth = Ears(), Mouth()
    if not await services_ok(ears, mouth):
        sys.exit("Ears/mouth services are not running: bash voice/start_services.sh")
    script = [] if a.script == "-" else [x.strip() for x in (a.script or (DEFAULT_SCRIPT if a.cmd == "fake" else CALL_SCRIPT)).split("|") if x.strip()]
    api = None if a.cmd == "fake" else PlivoAPI()
    state = {"host": None, "busy": False, "ears": ears, "mouth": mouth, "script": script, "api": api,
             "fake": a.cmd == "fake", "folders": [], "calls_done": asyncio.Event(),
             "mode": {"fake": "fake Plivo caller (automatic)", "call": "Plivo -> Linphone (agent calls you)",
                      "wait": "Linphone -> Plivo (you call)"}[a.cmd]}
    server = uvicorn.Server(uvicorn.Config(make_app(state), host="127.0.0.1", port=PORT, log_level="warning"))
    srv_task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.1)
    print("Starting the free tunnel...", flush=True)
    tunnel, host = await start_tunnel()
    state["host"] = host
    print(f"Tunnel ready: https://{host}", flush=True)
    try:
        if a.cmd == "fake":
            await fake_caller(host, script, mouth)
            await asyncio.wait_for(state["calls_done"].wait(), 30)
        else:
            e = env_read()
            if not e.get("PLIVO_APP_ID") or not e.get("PLIVO_SIP_USERNAME"):
                sys.exit("Run setup first: python -m voice.agent.plivo_call setup")
            api.post(f"Application/{e['PLIVO_APP_ID']}/", {"answer_url": f"https://{host}/answer",
                                                          "answer_method": "POST"})
            if a.cmd == "call":
                to = f"sip:{e['PLIVO_SIP_USERNAME']}@phone.plivo.com"
                r = api.post("Call/", {"from": e.get("PLIVO_PHONE_NUMBER") or "919800000001", "to": to,
                                       "answer_url": f"https://{host}/answer", "answer_method": "POST",
                                       "ring_timeout": 45})
                print(f"Calling your Linphone now... ({r.get('message', 'ok')})", flush=True)
            else:
                print("Waiting: call from Linphone now (dial any number, e.g. 1).", flush=True)
            await state["calls_done"].wait()
    finally:
        tunnel.terminate()
        server.should_exit = True
        await srv_task
    for f in state["folders"]:
        summary(f)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["setup", "fake", "call", "wait"])
    p.add_argument("--script", default="", help='lines to say, one per turn, separated by "|" ("-" = free talk)')
    a = p.parse_args()
    logger.remove()
    logger.add(str(ROOT / "logs" / "plivo_last_run.log"), level="INFO", mode="w", encoding="utf-8")
    logger.add(sys.stderr, level="INFO", format="<green>{time:HH:mm:ss}</green> {message}",
               filter=lambda r: r["name"].startswith("voice") or r["level"].no >= 30)
    if a.cmd == "setup":
        setup()
    else:
        asyncio.run(main(a))
