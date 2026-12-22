"""HTTP + WebSocket service.

Run:  uvicorn truckmatch.api:app --reload

Endpoints
  POST /register               create user account  {phone, name, role, company}
  GET  /me                     user profile + trial status (Authorization: <token>)
  POST /upload                 any data file (csv/xlsx/json/txt); loads are quoted, trucks registered
  POST /message                {"phone": "...", "text": "..."}  - any channel can call this
  GET  /deals, /deals/{id}     state and full conversation log of each deal
  WS   /ws?token=...           real-time chat via WebSocket
  GET  /webhook/whatsapp       Meta verification handshake
  POST /webhook/whatsapp       incoming WhatsApp Cloud API messages

Environment
  WA_TOKEN, WA_PHONE_ID, WA_VERIFY_TOKEN   WhatsApp Cloud API (messages are only logged if unset)
  ANTHROPIC_API_KEY                         enables Claude for understanding and phrasing
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime
import os
import shutil
import tempfile
from pathlib import Path

from fastapi import FastAPI, File, Request, UploadFile, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from .agents import Coordinator
from .cli import _load_models
from .ingest import ingest, parse_message, parse_phone, parse_feedback
from .llm import detect_language
from .matcher import Matcher
from .ratings import add_rating, get_average, get_ratings
from .users import register as reg_user, authenticate, trial_status
from .rewrite import LOADISH, cities_in, reparse
from .chat_answer import answer as chat_answer, is_question
from .calls import CallQueue, call_numbers, command_of, listed_trucks
from .ws import ConnectionManager

log = logging.getLogger("truckmatch")
app = FastAPI(title="TruckMatch", version="0.1.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173",
                   *filter(None, os.environ.get("CORS_ORIGINS", "").split(","))],   # other machines
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

co = Coordinator(Matcher(*_load_models()))
manager = ConnectionManager()
call_queue = CallQueue()


# ------------------------------------------------------------------ delivery

def _deliver():
    """Send everything in the outbox through WhatsApp if configured."""
    sent = []
    for m in co.drain():
        sent.append(m.__dict__)
        token, phone_id = os.environ.get("WA_TOKEN"), os.environ.get("WA_PHONE_ID")
        if not (token and phone_id and m.to):
            log.info("OUT %s %s: %s", m.role, m.to, m.text)
            continue
        import httpx
        httpx.post(f"https://graph.facebook.com/v21.0/{phone_id}/messages",
                   headers={"Authorization": f"Bearer {token}"},
                   json={"messaging_product": "whatsapp", "to": m.to.lstrip("+"), "type": "text",
                         "text": {"body": m.text}}, timeout=15)
    return sent


async def _deliver_and_push():
    """Drain outbox, send to WhatsApp, and push to connected WebSocket clients."""
    messages = list(co.drain())
    sent = []
    for m in messages:
        sent.append(m.__dict__)
        token, phone_id = os.environ.get("WA_TOKEN"), os.environ.get("WA_PHONE_ID")
        if not (token and phone_id and m.to):
            log.info("OUT %s %s: %s", m.role, m.to, m.text)
            continue
        import httpx
        httpx.post(f"https://graph.facebook.com/v21.0/{phone_id}/messages",
                   headers={"Authorization": f"Bearer {token}"},
                   json={"messaging_product": "whatsapp", "to": m.to.lstrip("+"), "type": "text",
                         "text": {"body": m.text}}, timeout=15)
    await manager.push_messages(messages)
    return sent


# ------------------------------------------------------------------ feedback handler

def _handle_feedback(phone: str, text: str) -> dict | None:
    """Try to parse feedback from a message.  Returns a response dict or None."""
    fb = parse_feedback(text)
    if fb is None:
        return None
    score, comment = fb
    deal = co.find_booked_deal(phone)
    if not deal:
        return {"understood": True, "feedback": True,
                "text": "Thank you for your feedback. We could not find a recent booking "
                        "to attach it to, but your comments have been noted."}

    # Determine who is being rated
    if deal.load.phone == phone:
        # Shipper is rating the truck owner
        th = deal.threads.get(deal.booked_truck)
        if not th:
            return None
        target_phone = th.truck.phone
        target_name = th.truck.owner_name
        target_role = "vehicle_provider"
    else:
        # Truck owner is rating the shipper
        target_phone = deal.load.phone
        target_name = deal.load.shipper_name
        target_role = "load_provider"

    add_rating(target_phone, target_role, phone, score, comment, deal.load.load_id)

    # Update in-memory truck rating if the target is a truck owner
    if target_role == "vehicle_provider":
        avg = get_average(target_phone)
        if avg["avg_score"] is not None:
            co.update_truck_rating(target_phone, avg["avg_score"])

    return {"understood": True, "feedback": True,
            "text": f"Thank you for your feedback! You rated {target_name} {score}/5."}


# ------------------------------------------------------------------ text handler

def _parse(text: str, sender: str):
    """parse_message, then (if the rules found no posting) the model rewrites it in words the parser knows."""
    kind, rec, issue = parse_message(text, sender)
    if rec is None and issue is None or (issue and kind == "load"):
        k2, r2, i2 = reparse(co.llm, text, sender)
        # "need truck mumbai to delhi": the rules already know a load provider wrote it. The model may fill in a
        # load, never turn it into an empty truck (that would offer him loads instead of calling truck owners).
        if r2 is not None and (kind is None or k2 == kind):
            return k2, r2, None
        if rec is None and issue is None and cities_in(text) >= 2 and any(w in text.lower() for w in LOADISH):
            return "load", None, {"source": "text", "text": text[:120], "problems": ["weight missing"]}
    return kind, rec, issue


def _handle_text(phone: str, text: str, name: str = ""):
    phone = parse_phone(phone)
    # Check for feedback first
    fb_result = _handle_feedback(phone, text)
    if fb_result is not None:
        return fb_result
    before = len(co.outbox)
    co.inbound(phone, text)
    if len(co.outbox) == before:
        # Not part of a live conversation: maybe a new requirement or an empty truck.
        kind, rec, issue = _parse(text, name or phone)
        if rec is None and (kind is None or is_question(text)):
            reply = chat_answer(co, phone, text)         # a question about the user's own deals: the model explains
            if reply:
                return {"understood": True, "answer": reply, "sent": _deliver()}
        if rec is not None:
            rec.phone = rec.phone or phone
            if kind == "load":
                co.post_load(rec, lang=detect_language(text))
            else:
                co.retry_waiting([rec])
        elif issue:
            return {"understood": False, "problems": issue["problems"]}
    return {"understood": True, "sent": _deliver()}


async def _handle_text_ws(phone: str, text: str, name: str = ""):
    """Same as _handle_text but delivers via WebSocket too."""
    phone = parse_phone(phone)
    if command_of(text):                            # app chat only, never from WhatsApp or /message
        return await _request_call(phone, text, command_of(text))
    # Check for feedback first
    fb_result = _handle_feedback(phone, text)
    if fb_result is not None:
        return fb_result
    before = len(co.outbox)
    co.inbound(phone, text)
    if len(co.outbox) == before:
        kind, rec, issue = await asyncio.to_thread(_parse, text, name or phone)
        if rec is None and (kind is None or is_question(text)):
            reply = await asyncio.to_thread(chat_answer, co, phone, text)   # explains from the user's own deals
            if reply:
                await _tell(phone, reply)
                return {"understood": True, "sent": []}
        if rec is not None:
            rec.phone = rec.phone or phone
            if kind == "load":
                co.post_load(rec, lang=detect_language(text))
            else:
                co.retry_waiting([rec])
        elif issue:
            hints = []
            for p in issue["problems"]:
                if "route" in p:
                    hints.append("Could not resolve the origin/destination cities. "
                                 "Please mention both clearly, e.g. 'Lucknow to Noida'")
                elif "weight" in p:
                    hints.append("Weight is required for loads. Add it like '10 ton' or '8000 kg'")
                elif "location" in p:
                    hints.append("Could not find the truck's current location. "
                                 "Please mention the city, e.g. 'at Bhiwandi'")
                else:
                    hints.append(p)
            return {"understood": False, "problems": hints}
        elif kind is None:
            return {"understood": False, "problems": [
                "Could not identify a load or truck requirement. "
                "Try something like 'Need truck Mumbai to Delhi 12 ton container' "
                "or 'Gaadi khali 32ft at Bhiwandi'"]}
    sent = await _deliver_and_push()
    return {"understood": True, "sent": sent}


# ------------------------------------------------------------------ call <number> / call all

async def _tell(phone: str, text: str):
    await manager.send_to(phone, {"type": "message", "role": "system", "ref": "", "text": text,
                                  "at": datetime.now().isoformat()})


async def _request_call(phone: str, text: str, command: str) -> dict:
    done = {"understood": True, "sent": []}
    if command == "stop":
        await _tell(phone, f"Stopped: {call_queue.clear()} calls not made. A call already on goes on.")
        return done
    mine = [d for d in co.deals.values() if d.load.phone == phone]
    load = mine[-1].load.to_dict() if mine else None
    if command == "one":
        numbers, bad = call_numbers(text)
        if bad:
            await _tell(phone, "Not a complete mobile number, skipped: " + ", ".join(bad))
        if not numbers:
            await _tell(phone, "That is not a complete mobile number, so no call was requested. "
                               "Example: call 9876543210  or  call 9876543210, 9123456780")
            return done
        trucks = [{"number": n, "name": "", "truck_no": ""} for n in numbers]
    else:
        trucks, load = [], None
        for d in reversed(mine):                    # the newest truck list sent to this person, and its load
            for e in reversed(d.log):
                if e.get("role") == "shipper" and e.get("dir") == "out" and not trucks:
                    trucks, load = listed_trucks(e["text"]), d.load.to_dict()
        if not trucks:
            await _tell(phone, "I have not sent you a list of trucks with phone numbers yet, so there is "
                               "nobody to call.")
            return done
    waiting = call_queue.put([{**t, "load": load} for t in trucks], requester=phone)
    what = (f"{load['origin'].title()} → {load['destination'].title()}, {load['weight_tonnes']} t" if load
            else "the demo Pune → Chennai load (you have not posted a load)")
    await _tell(phone, f"{len(trucks)} call(s) saved for {what}: " + ", ".join(t["number"] for t in trucks)
                + f". {waiting} waiting, called one by one. Type call stop to cancel.")
    return done


@app.get("/call/next")
def next_call():
    """Polled by voice/agent/dial_watch.py. Hands each request out once."""
    return call_queue.take() or {"number": None}


class CallResult(BaseModel):
    number: str
    result: str
    booked: bool = False
    price: float | None = None


@app.post("/call/result")
async def call_result(r: CallResult):
    dropped = call_queue.finished(r.booked)
    if r.booked:
        text = f"{r.number} accepted at ₹{r.price or 0:,.0f}. {dropped} remaining call(s) cancelled."
    else:
        text = f"{r.number}: {r.result}. {len(call_queue)} call(s) left."
    await _tell(call_queue.requester, text)
    return {"ok": True}


# ------------------------------------------------------------------ registration

class RegisterBody(BaseModel):
    phone: str
    name: str
    role: str
    company: str = ""


@app.post("/register")
def register(body: RegisterBody):
    phone = parse_phone(body.phone)
    if body.role not in ("load_provider", "vehicle_provider"):
        raise HTTPException(400, "role must be 'load_provider' or 'vehicle_provider'")
    result = reg_user(phone, body.name, body.role, body.company)
    result["trial"] = trial_status(phone)
    return result


@app.get("/me")
def me(request: Request):
    token = request.headers.get("authorization", "")
    user = authenticate(token)
    if not user:
        raise HTTPException(401, "Invalid or missing token")
    user["trial"] = trial_status(user["phone"])
    return user


# ------------------------------------------------------------------ WebSocket chat

@app.websocket("/ws")
async def websocket_chat(ws: WebSocket, token: str = ""):
    user = authenticate(token)
    if not user:
        await ws.close(code=4001, reason="Unauthorized")
        return
    phone = user["phone"]
    trial = trial_status(phone)

    await manager.connect(phone, ws)
    try:
        # Send the user's active deals on connect
        user_deals = [
            {"load_id": d.load.load_id, "route": f"{d.load.origin} → {d.load.destination}",
             "state": d.state, "price": d.price, "band": d.band, "truck": d.booked_truck}
            for d in co.deals.values()
            if d.load.phone == phone or any(t.truck.phone == phone for t in d.threads.values())
        ]
        await ws.send_json({"type": "init", "user": user, "trial": trial, "deals": user_deals})

        while True:
            data = await ws.receive_json()
            if data.get("type") == "message":
                # Check trial
                trial = trial_status(phone)
                if not trial or not trial["active"]:
                    await ws.send_json({"type": "error",
                                        "text": "Your free trial has expired. Please upgrade to continue."})
                    continue
                text = data.get("text", "").strip()
                if not text:
                    continue
                result = await _handle_text_ws(phone, text, user["name"])
                await ws.send_json({"type": "ack", **result})
    except WebSocketDisconnect:
        manager.disconnect(phone)
    except Exception as e:
        log.exception("WebSocket error for %s", phone)
        manager.disconnect(phone)


# ------------------------------------------------------------------ existing endpoints

class Inbound(BaseModel):
    phone: str
    text: str
    name: str = ""


@app.post("/message")
def message(m: Inbound):
    return _handle_text(m.phone, m.text, m.name)


@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    suffix = Path(file.filename or "x.csv").suffix
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        shutil.copyfileobj(file.file, tmp)
    try:
        loads, trucks, issues = ingest(tmp.name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        os.unlink(tmp.name)
    co.retry_waiting(trucks)
    for l in loads:
        co.post_load(l)
    return {"loads": len(loads), "trucks": len(trucks), "issues": issues, "sent": len(_deliver())}


@app.get("/deals")
def deals():
    return [{"load_id": d.load.load_id, "route": f"{d.load.origin} → {d.load.destination}",
             "state": d.state, "price": d.price, "band": d.band, "truck": d.booked_truck}
            for d in co.deals.values()]


@app.get("/deals/{load_id}")
def deal(load_id: str):
    d = co.deals.get(load_id)
    if not d:
        raise HTTPException(404)
    return {"load": d.load.to_dict(), "state": d.state, "price": d.price, "band": d.band,
            "ceiling": d.ceiling, "log": d.log}


@app.get("/ratings/{phone}")
def ratings(phone: str):
    phone = parse_phone(phone)
    avg = get_average(phone)
    recent = get_ratings(phone, limit=20)
    return {"phone": phone, **avg, "ratings": recent}


@app.get("/webhook/whatsapp", response_class=PlainTextResponse)
def wa_verify(request: Request):
    q = request.query_params
    if q.get("hub.verify_token") == os.environ.get("WA_VERIFY_TOKEN", "change-me"):
        return q.get("hub.challenge", "")
    raise HTTPException(403)


@app.post("/webhook/whatsapp")
async def wa_inbound(request: Request):
    body = await request.json()
    for entry in body.get("entry", []):
        for ch in entry.get("changes", []):
            v = ch.get("value", {})
            names = {c["wa_id"]: c.get("profile", {}).get("name", "") for c in v.get("contacts", [])}
            for msg in v.get("messages", []):
                if msg.get("type") == "text":
                    _handle_text(msg["from"], msg["text"]["body"], names.get(msg["from"], ""))
    return {"ok": True}
