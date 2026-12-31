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
import dataclasses
import logging
from datetime import date, datetime, timedelta, timezone
import os
import math
import re
import shutil
import tempfile
import threading
from pathlib import Path

from fastapi import FastAPI, File, Request, UploadFile, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from .agents import Coordinator, Message, opening_from_rate
from .cli import _load_models
from .ingest import _new_id, ingest, parse_message, parse_phone, parse_feedback
from .llm import detect_language
from .matcher import Matcher
from .ratings import add_rating, get_average, get_ratings
from .users import (register as reg_user, authenticate, trial_status, company_choices, set_companies, set_default_company,
                    default_company_of, DEFAULT_COMPANY, DEFAULT_COMPANIES)
from . import companies
from .rewrite import LOADISH, cities_in, reparse
from . import chat_record
from .ingest import DATE_WORD, TYPE_GIVEN, WEIGHT, find_money, parse_weight, find_material, missing_for_load, normalise_truck_type, parse_date
from .chat_answer import answer as chat_answer, is_question
from .calls import CallQueue, book_command_of, call_numbers, command_of, listed_trucks, parse as parse_call
from . import availability, db, trip
from .schemas import TRUCK_TYPES, Load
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
call_queue = CallQueue(os.environ.get("TRUCKMATCH_QUEUE_DIR", Path(__file__).resolve().parent.parent / "logs" / "call_queue"))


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
    for m in messages:                              # each message goes to the chat of its load
        if m.to:
            chat = _split(_load_chat[m.ref])[1] if m.ref in _load_chat else "main"
            chat_record.write_line(m.to, chat, "system", m.text)
            await manager.send_to(m.to, {"type": "message", "role": m.role, "ref": m.ref, "text": m.text,
                                         "chat": chat, "at": m.at})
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
    """A posting from the chat. A load needs route and weight. Truck type, date and goods may be left out (open body,
    today, none): the user is reminded and asked again before calls go out (_remind_missing)."""
    kind, rec, issue = _parse_any(text, sender)
    if kind == "load" and issue and rec is None:             # route or weight missing: name the other gaps too
        return kind, rec, {**issue, "problems": issue["problems"] + missing_for_load(text)}
    return kind, rec, issue


# ---------------------------------------------------------------- chats: one load per chat
# Each chat of a user has the key "<phone>#<chat id>". The app makes a chat id for every "New chat"; WhatsApp and
# /message have one chat, "main". A chat holds one load ("main" may hold several: the newest counts). Calls, changes
# and questions in a chat are about that chat's load only.
_chat_load: dict[str, str] = {}      # chat key -> its newest load id
_load_chat: dict[str, str] = {}      # load id -> chat key


def _ck(phone: str, chat: str = "main") -> str:
    return f"{phone}#{chat_record.safe_chat(chat)}"


def _split(ck: str) -> tuple[str, str]:
    phone, _, chat = ck.partition("#")
    return phone, chat or "main"


def _chat_deal(ck: str):
    return co.deals.get(_chat_load.get(ck, ""))


def _chat_deals(ck: str) -> list:
    return [d for d in co.deals.values() if _load_chat.get(d.load.load_id) == ck]


def _link(ck: str, deal) -> None:
    _chat_load[ck] = deal.load.load_id
    _load_chat[deal.load.load_id] = ck


def _route_of(L) -> str:
    return f"{L.origin.title()} → {L.destination.title()}"


# ---------------------------------------------------------------- truck type, date, goods left out
DEFAULT_SAID = {"truck type missing": "truck type (open body will be used)",
                "date missing": "loading date (today will be used)",
                "goods missing": "goods (the agent will tell owners that our team shares them)"}
GO_AHEAD = ["ok", "okay", "go", "go ahead", "proceed", "continue", "no problem", "koi baat nahi", "chalo", "done",
            "fine", "yes", "haan", "han", "theek hai", "thik hai", "sahi hai", "chalega"]
_pending: dict[str, dict] = {}     # chat key -> {"load_id", "missing": [...], "held": [call commands]}


SIZE_WORDS = re.compile(r"\b\d+(?:\.\d+)?\s*(?:ton|tons|tonne|tonnes|t|wheel|wheels|wheeler|chakka|chakke|feet|ft|foot)\b|\b(?:number|no\.?|option)\s*\d\b",
                        re.I)

COMPANY = "company missing"        # in a pending list: the load provider has 2-3 companies and has not said which one


def _company_ask(options: list[str]) -> str:
    return ("Which company is this load for? Reply with the number or the name:\n"
            + "\n".join(f"{i}. {c}" for i, c in enumerate(options, 1)))


SIZE = "truck size missing"        # in a pending list: the company takes only some truck sizes and the load has none (or a wrong one)
WOS = "weight or truck size"       # in a pending list: "12 ton" alone could be the goods or the truck: asked which
GW = "goods weight missing"        # in a pending list: only a truck size was given ("25 ton truck"): how many ton of goods


def _size_ask(company: str, bad: str = "", weight: float = 0, heavy: bool = False) -> str:
    opts, usual = companies.size_options(company), companies.default_size(company)
    fit = companies.fitting_sizes(company, weight) if weight else []
    head = (f"{weight:g} ton of goods cannot go on a {bad} truck: the truck must carry at least {weight:g} ton. " if heavy and bad
            else f"{bad} is not a truck size {company} takes. " if bad else "")
    if weight and opts and not fit and any(o.endswith(" ton") for o in opts):
        biggest = max((o for o in opts if o.endswith(" ton")), key=lambda o: companies.size_tonnes(o) or 0)
        return (head + f"No {company} truck carries {weight:g} ton of goods (the biggest is {biggest}). Change the goods "
                f"weight, e.g. 'make it {companies.size_tonnes(biggest):g} ton', or split the load into two.")
    if usual and fit and usual not in fit and companies.size_tonnes(usual) is not None and (companies.size_tonnes(usual) or 0) < weight:
        usual = ""                                            # the usual truck is too small for these goods
    return (head
            + f"Which truck size ({'feet' if opts and all(o.endswith(' feet') for o in opts) else 'ton'}) for this {company} load? It is needed before a call. {company} takes "
            f"{companies.size_note(company)} (open body). "
            + (f"For {weight:g} ton of goods: {', '.join(fit)}. " if fit and len(fit) < len([o for o in opts if o.endswith(' ton')]) else "")
            + (f"The usual is {usual}: reply yes to use it, or choose another.\n" if usual else "Reply with the number or the size:\n")
            + "\n".join(f"{i}. {o}" for i, o in enumerate(opts, 1)))


def _wos_ask(v: float) -> str:
    return (f"Is {v:g} ton the goods weight or the truck size? Reply 1 or 2:\n1. Goods weight: {v:g} ton of goods\n"
            f"2. Truck size: a {v:g} ton truck (then tell me the goods weight)")


def _gw_ask(L) -> str:
    tons = companies.size_tonnes(L.truck_size) or companies.size_tonnes(L.truck_wheels)
    return (f"How many ton of goods will go on the {L.truck_size + ' truck' if L.truck_size else 'truck'}?"
            + (f" It can be at most {tons:g} ton, e.g. '{min(tons, 10):g} ton'." if tons else " e.g. '10 ton'."))


def _heavy(L) -> str:
    """"12 ton of goods cannot go on a 9 ton truck" when the goods weigh more than the truck carries, else ""."""
    size = L.truck_size or L.truck_wheels
    tons = companies.size_tonnes(size)
    if tons and L.weight_tonnes and L.weight_tonnes > tons + 0.01:
        return f"{L.weight_tonnes:g} ton of goods cannot go on a {size} truck."
    return ""


_GOODS_PICK = re.compile(r"^\W*(?:1|one|goods?|weight|wajan|vajan|maal|mal|material|saman|samaan|load|माल|सामान)\b", re.I)
_TRUCK_PICK = re.compile(r"^\W*(?:2|two|trucks?|gaadi|gadi|vehicle|size|truck\s+size|गाड़ी|ट्रक)\b", re.I)


def _weight_or_size(text: str) -> str | None:
    """The reply to "goods weight or truck size?": "goods", "truck" or None."""
    t = text.strip().lower()
    return "goods" if _GOODS_PICK.match(t) else "truck" if _TRUCK_PICK.match(t) else None


def _goods_weight_in(text: str) -> float | None:
    """The goods weight in a reply: "10", "10 ton", "10 ton maal", "दस टन" (a truck-labelled figure is not it)."""
    figs = [v for v, label in companies.ton_figures(text) if label != "truck"]
    if figs:
        return figs[-1]
    m = re.fullmatch(r"\W*(\d+(?:\.\d+)?)\W*", text)
    if m:
        return float(m.group(1))
    found = [v for v, dim in companies.sizes_in(text) if dim == "tonnes"]
    return found[-1] if found else None


def _need_size(ck: str, deal, say: bool = True) -> None:
    """A company with size rules: the load must name a truck size it takes. Asked (and the calls held) until it does.
    Any load: the goods may not weigh more than the truck carries (a heavier load cannot be matched)."""
    L = deal.load
    open_now = (_pending.get(ck) or {}).get("missing", [])
    if WOS in open_now:                                     # first: is the figure the goods or the truck
        return
    heavy = _heavy(L) if GW not in open_now else ""
    rule = bool(L.company) and companies.has_size_rule(L.company)
    if heavy and not rule:                                  # no list to choose from: the size is dropped
        bad, L.truck_size = L.truck_size or L.truck_wheels, ""
        L.truck_wheels = "" if L.truck_wheels == bad else L.truck_wheels
        if say:
            co._send(_split(ck)[0], "shipper", L.load_id, f"{heavy} The truck size is removed. Send a truck of at least "
                     f"{L.weight_tonnes:g} ton (e.g. '{math.ceil(L.weight_tonnes):g} ton truck'), or the right goods weight.", deal)
        return
    if not heavy and (not rule or companies.size_ok(L.company, L.truck_size)):
        return
    bad = L.truck_size or (L.truck_wheels if heavy else "")
    L.truck_size = ""
    if heavy and L.truck_wheels == bad:
        L.truck_wheels = ""
    p = _pending.setdefault(ck, {"load_id": L.load_id, "missing": [], "held": []})
    if SIZE not in p["missing"]:
        p["missing"].append(SIZE)
    p["size_ask"] = _size_ask(L.company, bad, 0 if GW in p["missing"] else L.weight_tonnes,
                              heavy=bool(heavy) and (not rule or companies.size_ok(L.company, bad)))   # not a size it takes: said so
    if say:
        co._send(_split(ck)[0], "shipper", L.load_id, p["size_ask"], deal)


def _said(missing: list[str], company: str = "") -> str:
    """What will be used for what was not given. A company with usual goods (Berger: paint and putty) says them."""
    usual = companies.rules(company).get("goods") if company else ""
    return "; ".join((f"goods ({usual} will be used)" if m == "goods missing" and usual else DEFAULT_SAID[m])
                     for m in missing if m not in (COMPANY, SIZE, WOS, GW))


def _missing_note(missing: list[str], companies: list[str] | None = None, size_ask: str = "", company: str = "",
                  p: dict | None = None) -> str:
    """What is left to say. A company and a truck size cannot be skipped with "ok": the call needs them."""
    out = []
    if _said(missing, company):
        out.append("Not given: " + _said(missing, company) + ". Send them to add, e.g. 'container tomorrow paint', or reply ok "
                   "to go ahead like this. I will ask again before any call.")
    p = p or {}
    if COMPANY in missing and (companies or p.get("companies")):
        out.append(_company_ask(companies or p["companies"]))
    elif WOS in missing and p.get("wos") is not None:
        out.append(_wos_ask(p["wos"]))
    elif SIZE in missing and (size_ask or p.get("size_ask")):
        out.append(size_ask or p["size_ask"])
    elif GW in missing and p.get("load_id") in co.deals:
        out.append(_gw_ask(co.deals[p["load_id"]].load))
    return "\n\n".join(out)


def _note(p: dict, company: str) -> str:
    return _missing_note(p["missing"], company=company, p=p)


def _pick_company(options: list[str], text: str) -> str | None:
    """The company named by "2", "number 2" or its name (or a clear part of it). None if it is not one of them."""
    t = " ".join(text.lower().split())
    m = re.fullmatch(r"\W*(?:no\.?|number|option|company|#)?\s*([1-9])\W*", t)
    if m:
        i = int(m.group(1))
        return options[i - 1] if i <= len(options) else None
    named = [o for o in options if o.lower() in t]
    if len(named) == 1:
        return named[0]
    words = [o for o in options if t.strip(" .!") and len(t.strip(" .!")) >= 3 and t.strip(" .!") in o.lower()]
    return words[0] if len(words) == 1 else None


def _need_company(ck: str, deal, say: bool = True) -> None:
    """After a load is posted: one company is used as it is; 2-3 companies: ask which, before any call."""
    phone = _split(ck)[0]
    options = company_choices(phone)
    L = deal.load
    if L.company or not options:
        return
    if len(options) == 1:
        L.company = options[0]
        return
    chosen, explicit = default_company_of(phone)
    if explicit and chosen in options:                 # "set as default" in the form: new chats start with it, no question
        L.company = chosen
        return
    p = _pending.setdefault(ck, {"load_id": L.load_id, "missing": [], "held": []})
    if COMPANY not in p["missing"]:
        p["missing"].append(COMPANY)
    p["companies"] = options
    if say:
        co._send(phone, "shipper", L.load_id, _company_ask(options), deal)


def _release(ck: str, p: dict, deal, phone: str):
    """The user is done with the questions: run the held calls, unless the company is still open."""
    if COMPANY in p["missing"]:
        co._send(phone, "shipper", deal.load.load_id, _company_ask(p.get("companies") or company_choices(phone)), deal)
        return []
    if WOS in p["missing"]:                                # "ok": the figure is the goods weight
        p["missing"].remove(WOS)
        co._send(phone, "shipper", deal.load.load_id, f"Goods weight: {deal.load.weight_tonnes:g} ton.", deal)
        _need_size(ck, deal, say=False)
    if GW in p["missing"] and SIZE not in p["missing"]:
        co._send(phone, "shipper", deal.load.load_id, _gw_ask(deal.load), deal)
        return []
    usual = companies.default_size(deal.load.company)
    if usual and deal.load.weight_tonnes > (companies.size_tonnes(usual) or 1e9) + 0.01:
        usual = ""                                          # the usual truck cannot carry these goods: he must choose
    if SIZE in p["missing"] and usual:                     # "yes": the company's usual truck size
        deal.load.truck_size = usual
        p["missing"].remove(SIZE)
        co._send(phone, "shipper", deal.load.load_id, f"Truck size: {usual} (the usual for {deal.load.company}).", deal)
    if SIZE in p["missing"]:
        co._send(phone, "shipper", deal.load.load_id, p.get("size_ask") or _size_ask(deal.load.company), deal)
        return []
    if GW in p["missing"]:
        co._send(phone, "shipper", deal.load.load_id, _gw_ask(deal.load), deal)
        return []
    return _pending.pop(ck)["held"]


def _remind_missing(ck: str, text: str, deal) -> None:
    """After a load is posted: note what was left out and remember it until the user adds it or says ok."""
    missing = missing_for_load(text, deal.load.material)
    if missing:
        _pending[ck] = {"load_id": deal.load.load_id, "missing": missing, "held": []}
        co._send(_split(ck)[0], "shipper", deal.load.load_id, _missing_note(missing, company=deal.load.company), deal)
    else:
        _pending.pop(ck, None)


def _says_go_ahead(text: str) -> bool:
    low = " " + re.sub(r"[^a-z ]", " ", text.lower()) + " "
    return any(f" {w} " in low for w in GO_AHEAD)


CHANGE = re.compile(r"\b(change|changed|badlo|badal|badalna|instead|update|make it|kar do|kardo|karo|nahi|not)\b", re.I)


def _details_in(text: str, sender: str = "") -> dict:
    """Weight, truck type, date and goods named in a follow-up message ("container kal paint", "make it 14 ton").
    The last value named wins: "kal nahi parso" is the day after tomorrow. A route only with a change word."""
    low, out = text.lower(), {}
    goods = [v for v, label in companies.ton_figures(text) if label != "truck"]   # "25 ton truck" is no goods weight
    if goods and goods[-1] > 0:
        out["weight_tonnes"] = goods[-1]
    if any(re.search(rf"\b{re.escape(w)}\b", low) for w in TYPE_GIVEN):
        out["truck_type"] = normalise_truck_type(low)
    dates = [parse_date(m.group(1)) for m in DATE_WORD.finditer(text)]
    if dates and dates[-1]:
        out["pickup_date"] = dates[-1]
    goods = find_material(text)
    if goods != "general":
        out["material"] = goods
    price = find_money(text)                                  # "rate 42000 kar do": the price told to truck owners
    if price:
        out["budget_inr"] = price
    if CHANGE.search(text) and cities_in(text) and re.search(r"\b[a-z]{3,}\s+(?:to|se)\s+[a-z]{3,}", low):
        low_text = WEIGHT.sub(" ", low)                       # "change route to delhi to agra": from the 1st city on
        first = next((m.start() for m in re.finditer(r"[a-z]+", low_text) if cities_in(m.group(0))), 0)
        _, rec, _ = parse_message("need truck " + low_text[first:] + " 1 ton", sender)
        if rec is not None:
            out["origin"], out["destination"] = rec.origin, rec.destination
    return out


SAID_AS = {"weight_tonnes": lambda L: f"{L.weight_tonnes:g} t", "truck_type": lambda L: L.truck_type.replace("_", " "),
           "pickup_date": lambda L: L.pickup_date.strftime("%d %b"), "material": lambda L: L.material,
           "budget_inr": lambda L: f"rate ₹{L.budget_inr:,.0f} (told to truck owners)",
           "origin": _route_of}


def _open_load(ck: str):
    """The chat's load if it can still change: not booked, not cancelled."""
    d = _chat_deal(ck)
    return d if d and d.state not in ("booked", "cancelled") else None


def _repost(ck: str, deal, details: dict):
    """The load again with the new details: same id, new price and truck list. An unchanged truck list is not sent
    twice."""
    L = deal.load
    for k, v in details.items():
        setattr(L, k, v)
    shown, before = _last_list(ck), len(co.outbox)
    deal = co.post_load(L, lang=deal.lang)
    _link(ck, deal)
    db.save_load(deal.load)
    co.outbox[before:] = [m for m in co.outbox[before:] if m.text != shown]
    return deal


def _complete_pending(ck: str, text: str) -> list | None:
    """A reply to "Not given: ...", or any change to the chat's load ("make it 14 ton"). Details: the load is posted
    again with them (new price). "ok": the defaults stay. Returns the call commands that were held back (to run now),
    or None if the message is not about this."""
    phone = _split(ck)[0]
    p = _pending.get(ck)
    if p and p["load_id"] not in co.deals:
        _pending.pop(ck, None)
        p = None
    if is_question(text) or _fresh_draft(ck):
        return None
    if cities_in(text) >= 2 and not CHANGE.search(text):   # a new posting, not details for this one
        return None
    details = _details_in(text, phone)
    if not p:                                              # no details asked for: still, any change to the open load
        deal = _open_load(ck)
        typed = companies.size_in_request(text) if deal and companies.has_size_rule(deal.load.company) else ""
        if typed:                                          # "make it 14 wheel", "25 ton truck": the truck size of this load
            size, _ = companies.pick_size(deal.load.company, typed)
            tons = companies.size_tonnes(size) if size else None
            if size and tons and deal.load.weight_tonnes > tons + 0.01:
                co._send(phone, "shipper", deal.load.load_id,
                         _size_ask(deal.load.company, size, deal.load.weight_tonnes, heavy=True), deal)
                return []
            if size:
                deal.load.truck_size = size
                co._send(phone, "shipper", deal.load.load_id, f"Truck size: {size}.", deal)
            else:
                co._send(phone, "shipper", deal.load.load_id, _size_ask(deal.load.company, typed), deal)
            return []
        if not deal or not details or (re.search(r"\b(need|chahiye|required)\b", text.lower()) and not CHANGE.search(text)):
            return None
        deal = _repost(ck, deal, details)
        co._send(phone, "shipper", deal.load.load_id, "Updated: " + ", ".join(SAID_AS[k](deal.load) for k in details
                                                                              if k in SAID_AS) + ".", deal)
        _need_size(ck, deal)                               # a heavier load than the truck carries: the size is asked again
        return []
    deal = co.deals[p["load_id"]]
    if COMPANY in p["missing"]:                             # "2" or the company's name: the call will say it
        pick = _pick_company(p.get("companies") or company_choices(phone), text)
        if pick:
            deal.load.company = pick
            companies.log_load(deal)
            p["missing"].remove(COMPANY)
            co._send(phone, "shipper", deal.load.load_id, f"Company: {pick}.", deal)
            _need_size(ck, deal, say=False)                   # this company's sizes: asked next, if the load has none
            if p["missing"]:
                co._send(phone, "shipper", deal.load.load_id, _note(p, deal.load.company), deal)
                return []
            return _pending.pop(ck)["held"]
    if WOS in p["missing"] and COMPANY not in p["missing"]:
        pick = _weight_or_size(text)
        if pick == "goods":
            p["missing"].remove(WOS)
            co._send(phone, "shipper", deal.load.load_id, f"Goods weight: {deal.load.weight_tonnes:g} ton.", deal)
            _need_size(ck, deal, say=False)
            if p["missing"]:
                co._send(phone, "shipper", deal.load.load_id, _note(p, deal.load.company), deal)
                return []
            return _pending.pop(ck)["held"]
        if pick == "truck":
            p["missing"].remove(WOS)
            deal.load.truck_size = f"{p['wos']:g} ton"
            p["missing"].append(GW)
            co._send(phone, "shipper", deal.load.load_id, f"Truck size: {deal.load.truck_size}.", deal)
            _need_size(ck, deal, say=False)                 # a size the company does not take: asked first
            co._send(phone, "shipper", deal.load.load_id, _note(p, deal.load.company), deal)
            return []
    if GW in p["missing"] and not ({COMPANY, WOS, SIZE} & set(p["missing"])):
        w = _goods_weight_in(text)
        if w:
            tons = companies.size_tonnes(deal.load.truck_size) or companies.size_tonnes(deal.load.truck_wheels)
            if tons and w > tons + 0.01:
                co._send(phone, "shipper", deal.load.load_id, f"{w:g} ton of goods cannot go on a {deal.load.truck_size} truck. "
                         f"Send at most {tons:g} ton, or a bigger truck, e.g. '30 ton truck'.", deal)
                return []
            p["missing"].remove(GW)
            deal = _repost(ck, deal, {"weight_tonnes": w})
            co._send(phone, "shipper", deal.load.load_id, f"Goods weight: {w:g} ton.", deal)
            if p["missing"]:
                co._send(phone, "shipper", deal.load.load_id, _note(p, deal.load.company), deal)
                return []
            return _pending.pop(ck)["held"]
        if not details:
            co._send(phone, "shipper", deal.load.load_id, _gw_ask(deal.load), deal)
            return []
    if SIZE in p["missing"] and COMPANY not in p["missing"] and not CHANGE.search(text):
        size, looks = companies.pick_size(deal.load.company, text)
        tons = companies.size_tonnes(size) if size else None
        if size and tons and GW not in p["missing"] and deal.load.weight_tonnes > tons + 0.01:   # cannot carry the goods
            p["size_ask"] = _size_ask(deal.load.company, size, deal.load.weight_tonnes, heavy=True)
            co._send(phone, "shipper", deal.load.load_id, p["size_ask"], deal)
            return []
        if size:
            deal.load.truck_size = size
            p["missing"].remove(SIZE)
            co._send(phone, "shipper", deal.load.load_id, f"Truck size: {size}.", deal)
            rest = SIZE_WORDS.sub(" ", text, count=1)          # "25 ton , paint": the 25 ton is the truck, "paint" the goods
            details = _details_in(rest, phone) if rest.strip(" ,.;") else {}
            if not details:
                if p["missing"]:
                    co._send(phone, "shipper", deal.load.load_id, _note(p, deal.load.company), deal)
                    return []
                return _pending.pop(ck)["held"]
            text = rest                                         # on to the details below (goods, date, truck type)
        elif looks:                                           # a size, but not one this company takes
            p["size_ask"] = _size_ask(deal.load.company, text.strip()[:20])
            co._send(phone, "shipper", deal.load.load_id, p["size_ask"], deal)
            return []
    if details:
        p["missing"] = [m for m in p["missing"] if m in (COMPANY, SIZE, WOS, GW) or {"truck type missing": "truck_type",
                        "date missing": "pickup_date", "goods missing": "material"}[m] not in details]
        if "weight_tonnes" in details and WOS in p["missing"]:          # "make it 14 ton": the goods, said again
            p["missing"].remove(WOS)
        if "weight_tonnes" in details and GW in p["missing"]:
            p["missing"].remove(GW)
        deal = _repost(ck, deal, details)                   # same load id: new price and truck list for the details
        L = deal.load
        added = "Added: " + ", ".join(SAID_AS[k](L) for k in details if k in SAID_AS) + "."
        _need_size(ck, deal, say=False)                     # a new weight the truck cannot carry: the size is asked again
        if p["missing"] and not _says_go_ahead(text):
            co._send(phone, "shipper", L.load_id, added + " " + _note(p, L.company), deal)
            return []
        co._send(phone, "shipper", L.load_id, added, deal)
    elif not _says_go_ahead(text):
        return None
    elif _said(p["missing"], deal.load.company):
        co._send(phone, "shipper", deal.load.load_id, "OK, going ahead: " + _said(p["missing"], deal.load.company) + ".", deal)
    return _release(ck, p, deal, phone)


def _parse_any(text: str, sender: str):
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


EXAMPLE_LOAD = "Need truck Delhi to Meerut 12 ton paint open body tomorrow"


# ---------------------------------------------------------------- a load posting sent in parts, or step by step
# "mumbai to delhi", then "10 ton 26/12": no part is a load alone, so the parts are kept and joined. Each reply asks
# for ONE missing thing. "need truck" with nothing else starts the step-by-step questions: from, to, tons, then truck
# type, date and goods (each may be skipped). A load is posted as soon as route and weight are there (the step-by-step
# one after its last question).
DRAFT_MINUTES = 10                 # "main" (WhatsApp) only: an app chat is about one load, its parts never go stale
_draft: dict[str, dict] = {}       # chat key -> {"text", "from", "to", "goods", "ask", "guided", "asked", "at"}
_EMPTY_TRUCK = re.compile(r"\b(khali|khaali|empty|available)\b", re.I)
_LIST_ASK = re.compile(r"\b(numbers?|nambar|list|contacts?|owners?)\b", re.I)
GUIDE_START = re.compile(r"^\s*(i\s+)?(need\s+(a\s+)?truck|truck\s+chahiye|gaadi\s+chahiye|gadi\s+chahiye|"
                         r"new\s+load|post\s+(a\s+)?load|load\s+post(\s+karna\s+hai)?|guide\s+me|step\s+by\s+step|"
                         r"start)\W*$", re.I)
SKIP = re.compile(r"\b(skip|pata nahi|nahi pata|koi bhi|any|none|no|nahi|chhodo|chodo|later|baad mein)\b", re.I)
STEPS = ["from", "to", "weight", "type", "date", "goods"]
ASK = {"from": "Where from? (Kahan se?) e.g. Mumbai",
       "to": "Where to? (Kahan tak?) e.g. Delhi",
       "weight": "How many tons of material do you have? (Kitne ton maal hai?) e.g. 10",
       "type": "Truck type? open body / container / trailer / tanker / reefer / tipper / lcv. Say skip for open body.",
       "date": "Loading date? today / tomorrow / 26/12. Say skip for today.",
       "goods": "What goods? (Kya maal hai?) e.g. paint, steel. Say skip if not sure."}


def _fresh_draft(ck: str) -> dict | None:
    d = _draft.get(ck)
    if d and _split(ck)[1] == "main" and datetime.now() - d["at"] > timedelta(minutes=DRAFT_MINUTES):
        _draft.pop(ck, None)
        return None
    return d


def _new_draft(text: str = "", guided: bool = False) -> dict:
    return {"text": text, "from": "", "to": "", "goods": "", "ask": None, "guided": guided, "asked": [],
            "at": datetime.now()}


def _is_load_part(text: str, joining: bool) -> bool:
    """Route, weight or "need truck"; with parts already kept, also a date, truck type or goods."""
    low = text.lower()
    if is_question(text) or _EMPTY_TRUCK.search(text):
        return False
    if cities_in(text) or WEIGHT.search(text) or any(re.search(rf"\b{w}\b", low) for w in LOADISH):
        return True
    return joining and bool(DATE_WORD.search(text) or any(re.search(rf"\b{re.escape(w)}\b", low) for w in TYPE_GIVEN)
                            or find_material(text) != "general")


def _without_replaced(kept: str, new: str) -> str:
    """The kept parts minus what the new part names again: "10 ton" then "14 ton" keeps 14 only."""
    if WEIGHT.search(new):
        kept = WEIGHT.sub(" ", kept)
    if DATE_WORD.search(new):
        kept = DATE_WORD.sub(" ", kept)
    return re.sub(r"\s+", " ", kept).strip()


def _whole(d: dict) -> str:
    """The draft as one posting the parser knows."""
    route = f"{d['from']} to {d['to']}" if d["from"] and d["to"] else ""
    text = re.sub(r"\s+", " ", f"{route} {d['text']}").strip()
    return text if any(re.search(rf"\b{w}\b", text.lower()) for w in LOADISH) else f"need truck {text}".strip()


def _place(text: str) -> str:
    """A one-place answer ("Mumbai", "mumbai se", "from Pune"). Empty if it is not one."""
    words = [w for w in re.findall(r"[a-z]+", text.lower()) if w not in ("se", "from", "to", "tak", "till", "city")]
    return " ".join(words) if 0 < len(words) <= 3 and not re.search(r"\d", text) else ""


def _take_answer(d: dict, text: str):
    """The reply to the question asked. True: taken. False: not an answer (read it as a free part). None: ask again."""
    ask, low = d["ask"], text.lower()
    if ask in ("from", "to"):
        if cities_in(text) >= 2 or re.search(r"\b(to|se)\b.*\b[a-z]{3,}", low) and len(low.split()) > 2:
            return False
        place = _place(text)
        if not place:
            return False
        d[ask] = place
        return True
    if ask == "weight":
        m = WEIGHT.search(text) or re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*", text)
        if not m:
            return False
        d["text"] = _without_replaced(d["text"], text if WEIGHT.search(text) else "1 ton") + " " + (
            text if WEIGHT.search(text) else f"{m.group(1)} ton")         # "10 ton 26/12": the date is kept too
        return True
    if SKIP.search(text) and not any(re.search(rf"\b{re.escape(w)}\b", low) for w in TYPE_GIVEN):
        return True                                         # the default stays
    if ask == "type":
        if any(re.search(rf"\b{re.escape(w)}\b", low) for w in TYPE_GIVEN):
            d["text"] += " " + normalise_truck_type(low).replace("_", " ")
            return True
        return None
    if ask == "date":
        if DATE_WORD.search(text) and parse_date(DATE_WORD.search(text).group(1)):
            d["text"] = _without_replaced(d["text"], text) + " " + text
            return True
        return None
    if ask == "goods":
        goods = find_material(text)
        d["goods"] = goods if goods != "general" else " ".join(re.findall(r"[a-z]+", low)[:3])
        return bool(d["goods"]) or None
    return False


def _given(d: dict, step: str) -> bool:
    whole = _whole(d).lower()
    return {"type": lambda: any(re.search(rf"\b{re.escape(w)}\b", whole) for w in TYPE_GIVEN),
            "date": lambda: bool(DATE_WORD.search(whole)),
            "goods": lambda: bool(d["goods"]) or find_material(whole) != "general"}[step]()


def _next_step(ck: str, d: dict, sender: str, again: bool = False):
    """Ask the next missing thing, or return the posting when it is complete."""
    whole = _whole(d)
    kind, rec, issue = parse_message(whole, sender)
    if rec is None and (d["text"] or d["from"]) and not (issue and "weight" in " ".join(issue.get("problems", []))):
        kind, rec, issue = _parse(whole, sender)            # rules failed on the route: the model may still read it
    problems = " ".join((issue or {}).get("problems", []))
    if rec is None and "route" in problems and d["from"] and d["to"]:
        bad = f"{d['from']} to {d['to']}"
        d["from"] = d["to"] = ""
        d["ask"] = "from"
        return f"I could not find the route '{bad}'. Please send the city names again. " + ASK["from"]
    step = None
    if rec is None and ("route" in problems or not (cities_in(whole) or d["from"])):
        step = "to" if d["from"] else "from"
    elif rec is None:
        step = "weight"
    elif d["guided"]:
        step = next((s for s in ("type", "date", "goods") if s not in d["asked"] and not _given(d, s)), None)
    if step is None:
        _draft.pop(ck, None)
        if d["goods"]:
            rec.material = d["goods"]
        return whole, (kind, rec, issue), {"guided": d["guided"]}
    if step in ("type", "date", "goods"):
        d["asked"].append(step)
    d["ask"], d["at"] = step, datetime.now()
    _draft[ck] = d
    if again:
        return "Sorry, I did not get that. " + ASK[step]
    if d["guided"]:
        return f"Step {STEPS.index(step) + 1}/6: {ASK[step]}"
    return f"Noted: '{whole}'. {ASK[step]}"


def _posting_parts(ck: str, text: str, sender: str):
    """A load posting coming in parts or step by step. Returns a question (str), (whole text, parse result, options)
    when the posting is complete, or None when the message is not part of a load posting."""
    phone, chat = _split(ck)
    if chat != "main" and _chat_deal(ck):                  # this chat already has its load
        return None
    d = _fresh_draft(ck)
    if GUIDE_START.match(text) and not (d and d["guided"]):
        return _next_step(ck, _new_draft(guided=True), sender)
    if d and d.get("ask") and not is_question(text):
        taken = _take_answer(d, text)
        if taken is None:
            if d["ask"] in d["asked"]:
                d["asked"].remove(d["ask"])
            return _next_step(ck, d, sender, again=True)
        if taken:
            return _next_step(ck, d, sender)
    joining = d is not None and not (cities_in(text) >= 2 and cities_in(_whole(d)) >= 2)   # a second route: new posting
    if not _is_load_part(text, joining):
        return None
    if joining:
        if cities_in(text) >= 2 or re.search(r"\b[a-z]{3,}\s+(?:to|se)\s+[a-z]{3,}", text.lower()):
            d["from"] = d["to"] = ""                        # a route in words replaces one given step by step
        d["text"] = f"{_without_replaced(d['text'], text)} {text}".strip()
    else:
        d = _new_draft(text)
    return _next_step(ck, d, sender)


def _last_list(ck: str) -> str | None:
    """The newest message with truck owners' numbers in this chat."""
    for d in reversed(_chat_deals(ck)):
        for e in reversed(d.log):
            if e.get("role") == "shipper" and e.get("dir") == "out" and listed_trucks(e["text"]):
                return e["text"]
    return None


def _list_reply(ck: str, text: str) -> str | None:
    """"truck owners numbers?": the list again, or why there is none. Any question while a posting is half done:
    what is still missing (there is no price or truck to talk about yet)."""
    d = _fresh_draft(ck)
    asks_list = _LIST_ASK.search(text) and not cities_in(text) and not WEIGHT.search(text)
    if not asks_list and not (d and is_question(text) and not cities_in(text) and not WEIGHT.search(text)):
        return None
    shown = _last_list(ck) if asks_list else None
    if shown:
        return shown
    if d:
        return (f"Your load is not posted yet. I have: '{_whole(d)}'. " + ASK.get(d.get("ask") or "", "")).strip()
    return f"No load posted yet, so there are no numbers. Send one like '{EXAMPLE_LOAD}'."


def _hints(problems: list[str]) -> list[str]:
    """What the user is told for each missing part of a posting."""
    out = []
    for p in problems:
        if "route" in p:
            out.append("Could not resolve the origin/destination cities. Please mention both clearly, e.g. 'Lucknow to Noida'")
        elif "weight" in p:
            out.append("Weight is required for loads. Add it like '10 ton' or '8000 kg'")
        elif p in DEFAULT_SAID:
            out.append("Also not given: " + DEFAULT_SAID[p])
        elif "location" in p:
            out.append("Could not find the truck's current location. Please mention the city, e.g. 'at Bhiwandi'")
        else:
            out.append(p)
    if any("weight" in p or "route" in p for p in problems):
        out.append(f"Example: '{EXAMPLE_LOAD}'")
    return out


def _post_load(ck: str, rec, text: str, lang: str, remind: bool = True):
    """Post a load in this chat. A chat of the app holds one load: a second one is refused (str: what to tell)."""
    phone, chat = _split(ck)
    old = _chat_deal(ck)
    if chat != "main" and old:
        _draft.pop(ck, None)
        return (f"This chat is for the {_route_of(old.load)} load. Tap + New chat to post another load, "
                "or change this one, e.g. 'make it 14 ton'.")
    rec.phone = rec.phone or phone
    options = company_choices(phone)
    if rec.company not in options:                          # only a company the user registered can be said on a call
        rec.company = options[0] if len(options) == 1 else ""
    mine = next((d.load.company for d in _chat_deals(ck) if d.load.company), "")
    if mine:                                                # this chat belongs to one company: its loads only
        if rec.company and rec.company != mine:
            return (f"This chat is for {mine} loads only. Tap + New chat to post a load for {rec.company}.")
        rec.company = mine
    wos = gw = None
    if text and remind:                                     # typed in the chat (not the form, not step by step)
        figs = companies.ton_figures(text)
        goods = [v for v, label in figs if label == "goods"]
        trucks = [v for v, label in figs if label == "truck"]
        plain = [v for v, label in figs if label is None]
        other = companies.size_in_request(text)
        other = other if other and not other.endswith(" ton") else ""          # wheels / feet: always the truck
        if goods:
            rec.weight_tonnes = goods[-1]                   # "25 ton truck, 20 ton maal": 20 is the goods
        elif plain and (trucks or other):
            rec.weight_tonnes = plain[0]                    # "12 ton, 25 ton truck": 12 is the goods
        elif trucks:
            gw = trucks[-1]                                 # only a truck size: the goods weight is asked
        elif len(plain) == 1 and not (rec.truck_size or rec.truck_wheels or rec.truck_feet or other):
            wos = plain[0]                                  # "12 ton" alone: goods or truck? asked
        if not rec.truck_size:
            rec.truck_size = f"{trucks[-1]:g} ton" if trucks else other
    elif not rec.truck_size:
        rec.truck_size = companies.size_in_request(text)    # "14 wheel", "25 ton truck" said in the posting
    deal = co.post_load(rec, lang=lang)
    _link(ck, deal)
    try:                                                    # owners who said on a call their truck will be free near here
        soon = availability.chat_lines(deal.load.origin, deal.load.pickup_date, truck_type=deal.load.truck_type)
    except Exception:
        log.exception("could not list the trucks free soon")
        soon = ""
    if soon:
        co._send(phone, "shipper", deal.load.load_id, soon, deal)
    db.save_load(deal.load)                                 # kept in the database: route, weight, size, company, goods
    if remind:
        _remind_missing(ck, text, deal)
    else:
        _pending.pop(ck, None)
    _need_company(ck, deal)
    if wos is not None or gw is not None:                   # goods or truck: asked (after the company), calls held
        p = _pending.setdefault(ck, {"load_id": deal.load.load_id, "missing": [], "held": []})
        if wos is not None:
            p["missing"].append(WOS)
            p["wos"] = wos
        else:
            p["missing"].append(GW)
        if COMPANY not in p["missing"]:
            co._send(phone, "shipper", deal.load.load_id, _wos_ask(wos) if wos is not None else _gw_ask(deal.load), deal)
    _need_size(ck, deal)                                    # after the company: its sizes (form, chat), before any call
    companies.log_load(deal)                                # a row in the company's md (if the company is known now)
    if companies.requested_size(deal.load):                 # what was selected is shown in the chat and said on the call
        co._send(phone, "shipper", deal.load.load_id,
                 f"Truck size for this load: {companies.requested_size(deal.load)}. The truck owner is asked for it on the call.", deal)
    return deal


def _inbound(ck: str, text: str):
    """A reply in a live conversation of this chat: a truck owner's offer, or the load provider approving a quote."""
    phone, chat = _split(ck)
    for tid, t in co.trucks.items():
        if t.phone == phone and tid in co.truck_busy:
            busy = co.deals.get(co.truck_busy[tid])
            if busy and companies.alert_if_big_truck(busy.load, phone, text, "chat"):      # e.g. Berger: a 30 ton truck
                co._send(busy.load.phone, "shipper", busy.load.load_id,                  # the load provider's chat is told
                         companies.big_truck_note(busy.load, phone, companies.mentioned_tonnes(busy.load.company, text)), busy)
            return co.carrier_reply(tid, text)
    mine = [d for d in _chat_deals(ck) if d.state in ("quoted", "need_approval")]
    if mine:
        return co.shipper_reply(mine[-1].load.load_id, text)
    if chat == "main" and not _chat_deals(ck):              # loads from a file upload have no chat
        return co.inbound(phone, text)
    return None


def _chat_answer(ck: str, text: str):
    phone, chat = _split(ck)
    return chat_answer(co, phone, text, load_ids=None if chat == "main" else [_chat_load.get(ck, "")])


# ---------------------------------------------------------------- repeat a past load
REPEAT = re.compile(r"^\s*(repeat|same as last( time)?|same load|same again|wahi load|wahi wala|phir se|dobara)\b", re.I)


def _repeat(ck: str, text: str, load_id: str | None = None):
    """A past load again, as a new load in this chat: same route, weight, truck type and goods; the date said, or today.
    Returns a line for the user when it cannot."""
    phone = _split(ck)[0]
    src = co.deals.get(load_id) if load_id else None
    if src is None:
        mine = [d for d in co.deals.values() if d.load.phone == phone and _load_chat.get(d.load.load_id) != ck]
        src = mine[-1] if mine else None
    if src is None or src.load.phone != phone:
        return "There is no earlier load to repeat. Post one like '" + EXAMPLE_LOAD + "'."
    dates = [parse_date(m.group(1)) for m in DATE_WORD.finditer(text)]
    L = dataclasses.replace(src.load, load_id=_new_id("L"),
                            pickup_date=dates[-1] if dates and dates[-1] else date.today())
    before = len(co.outbox)
    r = _post_load(ck, L, text, src.lang, remind=False)
    if isinstance(r, str):
        return r
    co.outbox.insert(before, Message(phone, "shipper", L.load_id, (
        f"Repeated: {_route_of(L)}, {L.weight_tonnes:g} t, {L.truck_type.replace('_', ' ')}, "
        f"{L.material if L.material != 'general' else 'goods not given'}, loading {L.pickup_date.strftime('%d %b')}. "
        "Change anything, e.g. 'date kal kar do' or 'container'.")))
    return None


# ---------------------------------------------------------------- the load form
# "form", "give form", "form do", "form bhejo": the app opens the form in this chat.
FORM_ASK = re.compile(r"^\s*((please|pls|plz)\s+)?((give|send|show|open|fill)\s+(me\s+)?(the\s+|a\s+)?)?form"
                      r"(\s+(do|dijiye|dedo|de do|bhejo|bhejiye|chahiye|kholo|dikhao|please|pls|plz|bharna hai|bharunga))?\W*$",
                      re.I)


async def _open_form(phone: str, chat: str) -> dict:
    d = _chat_deal(_ck(phone, chat))
    if chat != "main" and d:
        await _tell(phone, f"This chat is for the {_route_of(d.load)} load. Tap + New chat to fill a form for "
                           "another load.", chat)
    else:
        await _tell(phone, "Opening the form. Fill from, to and tons; the rest is optional.", chat)
        await manager.send_to(phone, {"type": "open_form", "chat": chat})
    return {"understood": True, "sent": []}

def _form_line(f: dict) -> str:
    parts = [f"{f.get('from', '')} → {f.get('to', '')}", f"{f.get('weight', '')} t", f.get("truck_type") or "open body",
             f.get("date") or "today", f.get("goods") or "goods not given"]
    if f.get("budget"):
        parts.append(f"budget ₹{f['budget']}")
    if f.get("company"):
        parts.append(f"company {f['company']}")
    sizes = [f.get(k) for k in ("truck_ton", "truck_wheels", "truck_feet", "truck_size") if f.get(k)]
    if sizes:
        parts.append("truck size " + ", ".join(dict.fromkeys(str(x) for x in sizes)))
    return "Form: " + ", ".join(str(p).replace("_", " ") for p in parts)


def _form_load(f: dict, sender: str):
    """A load from the form's fields. (load, None) or (None, problems)."""
    origin, dest = str(f.get("from") or "").strip(), str(f.get("to") or "").strip()
    try:
        w = float(f.get("weight") or 0)
    except (TypeError, ValueError):
        w = 0
    problems = ([] if origin and dest else ["route missing"]) + ([] if w > 0 else ["weight missing"])
    if problems:
        return None, problems
    kind, rec, issue = _parse_any(f"need truck {origin} to {dest} {w:g} ton", sender)
    if rec is None or kind != "load":
        return None, (issue or {}).get("problems") or ["route not understood"]
    rec.truck_type = f.get("truck_type") if f.get("truck_type") in TRUCK_TYPES else "open_body"
    try:
        rec.pickup_date = date.fromisoformat(str(f.get("date")))
    except ValueError:
        rec.pickup_date = date.today()
    rec.material = re.sub(r"\s+", " ", str(f.get("goods") or "")).strip().lower()[:40] or "general"
    try:
        rec.budget_inr = float(f.get("budget")) if f.get("budget") and float(f.get("budget")) > 0 else None
    except (TypeError, ValueError):
        rec.budget_inr = None
    rec.notes = str(f.get("notes") or "")[:300]
    rec.company = " ".join(str(f.get("company") or "").split())      # checked against the user's companies when posted
    clean = lambda k: " ".join(str(f.get(k) or "").split())[:20]
    ton, wheels, feet = clean("truck_ton") or clean("truck_size"), clean("truck_wheels"), clean("truck_feet")
    if companies.pair_mismatch(ton, wheels):                  # "25 ton" with "10 wheel": the ton one is kept
        wheels = ""
    rec.truck_size = companies.primary_size(rec.company, ton, wheels, feet)   # the one the company's rule checks
    rec.truck_wheels = wheels if wheels != rec.truck_size else ""
    rec.truck_feet = feet if feet != rec.truck_size else ""
    return rec, None


def _handle_text(phone: str, text: str, name: str = ""):
    """/message and WhatsApp: one chat, "main"."""
    phone = parse_phone(phone)
    chat_record.write_line(phone, "main", "user", text)
    result = _handle_sync(phone, text, name)
    for line in [result.get("answer"), *(result.get("problems") or []), *(m["text"] for m in result.get("sent") or [])]:
        if line:
            chat_record.write_line(phone, "main", "system", line)
    _save(_ck(phone))
    return result


def _handle_sync(phone: str, text: str, name: str = ""):
    ck = _ck(phone)
    # Check for feedback first
    fb_result = _handle_feedback(phone, text)
    if fb_result is not None:
        return fb_result
    before = len(co.outbox)
    _inbound(ck, text)
    if len(co.outbox) == before:
        # Not part of a live conversation: maybe a new requirement or an empty truck.
        listed = _list_reply(ck, text)
        if listed:
            return {"understood": True, "answer": listed, "sent": []}
        step = _posting_parts(ck, text, name or phone)
        if isinstance(step, str):
            return {"understood": True, "answer": step, "sent": []}
        opts = {}
        if step:
            text, (kind, rec, issue), opts = step
        else:
            kind, rec, issue = _parse(text, name or phone)
        if rec is None and (kind is None or is_question(text)):
            reply = _chat_answer(ck, text)               # a question about the user's own deals: the model explains
            if reply:
                return {"understood": True, "answer": reply, "sent": _deliver()}
        if rec is not None:
            if kind == "load":
                _post_load(ck, rec, text, detect_language(text), remind=not opts.get("guided"))
            else:
                rec.phone = rec.phone or phone
                co.retry_waiting([rec])
        elif issue:
            return {"understood": False, "problems": _hints(issue["problems"])}
    return {"understood": True, "sent": _deliver()}


def _title(ck: str) -> str:
    d = _chat_deal(ck)
    if d:
        L = d.load
        return f"{_route_of(L)}, {L.weight_tonnes:g} t" + (f" · {L.company}" if L.company else "")
    dr = _draft.get(ck)
    if dr and (dr["from"] or dr["text"]):
        return re.sub(r"^need truck\s*", "", _whole(dr)).strip()[:40] or "New load"
    return "New chat"


def _save(ck: str) -> None:
    phone, chat = _split(ck)
    chat_record.save(phone, chat, _title(ck), _draft.get(ck), _pending.get(ck), _chat_deals(ck))


def _chat_list(phone: str) -> list[dict]:
    """The user's chats for the app's list, with each chat's load as it is now."""
    out = []
    for c in chat_record.list_chats(phone):
        d = co.deals.get(c.get("load_id") or "")
        out.append({**c, "state": d.state if d else None, "price": d.price if d else None,
                    "route": _route_of(d.load) if d else None, "company": (d.load.company or None) if d else None})
    return out


def clear_chat(phone: str, chat: str) -> None:
    """The chat's lines and half-typed posting go; its load stays (the chat goes on with it)."""
    ck = _ck(phone, chat)
    _draft.pop(ck, None)
    chat_record.archive(phone, chat, lines_only=True)
    if _chat_deals(ck) or _pending.get(ck):
        _save(ck)
    else:
        chat_record.archive(phone, chat)                    # nothing left in it: not listed any more


def delete_chat(phone: str, chat: str) -> None:
    """The chat goes, with its load and that load's waiting calls. A booked load is kept for the office."""
    ck = _ck(phone, chat)
    for d in _chat_deals(ck):
        lid = d.load.load_id
        _load_chat.pop(lid, None)
        if d.state != "booked":
            co.deals.pop(lid, None)
            call_queue.drop_load(lid)
            for tid in [t for t, l in co.truck_busy.items() if l == lid]:
                co.truck_busy.pop(tid, None)
    for store in (_chat_load, _draft, _pending):
        store.pop(ck, None)
    chat_record.archive(phone, chat)


def restore() -> int:
    """After a restart: every chat's loads, half-typed posting and open details come back from logs/chats. The loads
    are priced again quietly (the user saw those messages before). Returns the loads restored."""
    n = 0
    for digits, chat, rec in chat_record.load_all():
        ck = _ck("+" + digits, chat)
        for item in rec.get("loads", []):
            L = item["load"]
            if L.load_id in co.deals:
                continue
            before = len(co.outbox)
            deal = co.post_load(L, lang=item.get("lang"))
            del co.outbox[before:]
            if item.get("state") in ("booked", "cancelled"):
                deal.state, deal.price, deal.booked_truck = item["state"], item.get("price"), item.get("booked_truck")
            deal.calls = item.get("calls") or []
            _link(ck, deal)
            n += 1
        if rec.get("draft"):
            _draft[ck] = {**_new_draft(), **rec["draft"]}
        p = rec.get("pending")
        if p and p.get("load_id") in co.deals:
            _pending[ck] = {**p, "held": [tuple(h) for h in p.get("held", [])]}
    return n


@app.on_event("startup")
def _restore_on_start():
    log.info("chat restored: %d load(s)", restore())
    restore_calls()
    threading.Thread(target=_copy_old_data_to_database, daemon=True).start()


def restore_calls() -> None:
    """After a restart: the waiting calls come back from logs/call_queue (per user), and each chat is told."""
    for requester, (kept, dropped) in call_queue.load().items():
        phone, chat = _split(requester)
        if kept:
            chat_record.write_line(phone, chat, "system", f"The backend restarted: {kept} waiting call(s) are kept and "
                                   "will go one by one. Type call stop to cancel.")
        if dropped:
            chat_record.write_line(phone, chat, "system", f"The backend restarted: {dropped} call(s) waiting for over an "
                                   "hour were not made. Type call again (or call all) to make them.")
    log.info("call queue restored: %d waiting", len(call_queue))


def _copy_old_data_to_database():
    """Once, in the background: the users (SQLite) and the chats saved as files before the database are copied into it."""
    try:
        from .users import _db as users_db
        for row in users_db().execute("SELECT phone, name, role, company, registered_at FROM users").fetchall():
            db.save_user(dict(row))
        n = db.backfill_chats(chat_record.DIR)
        if n:
            log.info("database: %d old chat line(s) copied in", n)
    except Exception:
        log.exception("copying the old users and chats into the database failed")


async def _handle_text_ws(phone: str, text: str, name: str = "", chat: str = "main"):
    """Same as _handle_text but delivers via WebSocket too. Every line is written down and the chat's state saved."""
    phone, chat = parse_phone(phone), chat_record.safe_chat(chat)
    chat_record.write_line(phone, chat, "user", text)
    result = await _handle_ws(phone, chat, text, name)
    for p in result.get("problems") or []:
        chat_record.write_line(phone, chat, "system", p)
    _save(_ck(phone, chat))
    return result


async def _handle_form_ws(phone: str, form: dict, name: str = "", chat: str = "main"):
    """The load form: the fields are the load, nothing to guess."""
    phone, chat = parse_phone(phone), chat_record.safe_chat(chat)
    ck = _ck(phone, chat)
    chat_record.write_line(phone, chat, "user", _form_line(form))
    rec, problems = await asyncio.to_thread(_form_load, form, name or phone)
    if rec is None:
        result = {"understood": False, "problems": _hints(problems)}
        for p in result["problems"]:
            chat_record.write_line(phone, chat, "system", p)
    else:
        rec.phone = phone
        r = _post_load(ck, rec, "", "en", remind=False)
        if isinstance(r, str):
            await _tell(phone, r, chat)
        result = {"understood": True, "sent": await _deliver_and_push()}
    _save(ck)
    return result


async def _handle_repeat_ws(phone: str, load_id: str, chat: str):
    """The Repeat button of a past load: the same load again in a new chat."""
    phone, chat = parse_phone(phone), chat_record.safe_chat(chat)
    ck = _ck(phone, chat)
    chat_record.write_line(phone, chat, "user", "Repeat")
    said = _repeat(ck, "", load_id)
    if said:
        await _tell(phone, said, chat)
    result = {"understood": True, "sent": await _deliver_and_push()}
    _save(ck)
    return result


async def _handle_ws(phone: str, chat: str, text: str, name: str = ""):
    ck = _ck(phone, chat)
    command = parse_call(text)                      # app chat only, never from WhatsApp or /message
    if command:
        return await _request_call(ck, text, command)
    # Check for feedback first
    fb_result = _handle_feedback(phone, text)
    if fb_result is not None:
        return fb_result
    if FORM_ASK.match(text):
        return await _open_form(phone, chat)
    if REPEAT.match(text):
        said = _repeat(ck, text)
        if said:
            await _tell(phone, said, chat)
        return {"understood": True, "sent": await _deliver_and_push()}
    held = _complete_pending(ck, text)              # before inbound: "container kal" is not a yes to the price
    if held is not None:
        if _says_go_ahead(text):
            _inbound(ck, text)                      # "ok" also approves the quoted price, as before
        sent = await _deliver_and_push()
        for t, command in held:                     # calls asked for before the details were settled
            await _request_call(ck, t, command)
        return {"understood": True, "sent": sent}
    before = len(co.outbox)
    _inbound(ck, text)
    if len(co.outbox) == before:
        listed = _list_reply(ck, text)
        if listed:
            await _tell(phone, listed, chat)
            return {"understood": True, "sent": []}
        step = await asyncio.to_thread(_posting_parts, ck, text, name or phone)
        if isinstance(step, str):                   # part of a load: kept, and the user is asked the next thing
            await _tell(phone, step, chat)
            return {"understood": True, "sent": []}
        opts = {}
        if step:
            text, (kind, rec, issue), opts = step   # the parts joined: one whole posting
        else:
            kind, rec, issue = await asyncio.to_thread(_parse, text, name or phone)
        if rec is None and (kind is None or is_question(text)):
            reply = await asyncio.to_thread(_chat_answer, ck, text)   # explains from this chat's load
            if reply:
                await _tell(phone, reply, chat)
                return {"understood": True, "sent": []}
        if rec is not None:
            if kind == "load":
                r = _post_load(ck, rec, text, detect_language(text), remind=not opts.get("guided"))
                if isinstance(r, str):
                    await _tell(phone, r, chat)
                    return {"understood": True, "sent": []}
            else:
                rec.phone = rec.phone or phone
                co.retry_waiting([rec])
        elif issue:
            return {"understood": False, "problems": _hints(issue["problems"])}
        elif kind is None:
            return {"understood": False, "problems": [
                "Could not identify a load or truck requirement. "
                f"Try something like '{EXAMPLE_LOAD}' "
                "or 'Gaadi khali 32ft at Bhiwandi'"]}
    sent = await _deliver_and_push()
    return {"understood": True, "sent": sent}


# ------------------------------------------------------------------ call <number> / call all

async def _tell(phone: str, text: str, chat: str = "main"):
    chat_record.write_line(phone, chat, "system", text)
    await manager.send_to(phone, {"type": "message", "role": "system", "ref": "", "text": text, "chat": chat,
                                  "at": datetime.now().isoformat()})


async def _request_call(ck: str, text: str, command=None) -> dict:
    phone, chat = _split(ck)
    if not isinstance(command, dict):                   # held before a restart, or the old one-word form
        command = parse_call(text) or {"stage": "call", "mode": "list", "numbers": [], "labels": [], "bad": []}
    stage = command["stage"]                            # "book" is the second call: terms, then a final yes
    done = {"understood": True, "sent": []}
    if command["mode"] == "stop":
        await _tell(phone, f"Stopped: {call_queue.clear(phone)} calls not made. A call already on goes on.", chat)
        return done
    p = _pending.get(ck)
    if p and p["load_id"] in co.deals:                  # truck type / date / goods not settled: ask first
        if not any(h[1] == command for h in p["held"]):     # "call X" sent again: held once, so said once
            p["held"].append((text, command))
        pc = co.deals[p["load_id"]].load.company
        said = ("Before calling: " + _said(p["missing"], pc) + ". Send them, or reply ok to call like this." if _said(p["missing"], pc)
                else "Before calling:")
        ask = _missing_note([m for m in p["missing"] if m in (COMPANY, WOS, SIZE, GW)], company=pc,
                            p={**p, "companies": p.get("companies") or company_choices(phone)})
        if ask:
            said = (said + "\n\n" if _said(p["missing"], pc) else said + " ") + ask
        await _tell(phone, said, chat)
        return done
    mine = _chat_deals(ck)
    if mine and not mine[-1].load.company:              # posted before the companies were added: ask before this call
        _need_company(ck, mine[-1], say=False)
        p = _pending.get(ck)
        if p and COMPANY in p["missing"]:
            p["held"].append((text, command))
            await _tell(phone, "Before calling:\n\n" + _company_ask(p["companies"]), chat)
            return done
    if mine and mine[-1].load.company:                  # a size the company takes: asked before the call, as for the company
        _need_size(ck, mine[-1], say=False)
        p = _pending.get(ck)
        if p and SIZE in p["missing"]:
            p["held"].append((text, command))
            await _tell(phone, "Before calling:\n\n" + p["size_ask"], chat)
            return done
    deal = mine[-1] if mine else None
    load = deal.load.to_dict() if deal else None
    if deal and deal.state == "booked":
        await _tell(phone, f"{_route_of(deal.load)} is already booked with {_who(_entry(deal, deal.booked_truck))}. "
                           "Tap + New chat for another load.", chat)
        return done
    if command["bad"]:
        await _tell(phone, "Not a complete mobile number, skipped: " + ", ".join(command["bad"]), chat)
    listed = {t["number"]: t for d in mine for e in d.log if e.get("role") == "shipper" and e.get("dir") == "out"
              for t in listed_trucks(e["text"])}               # names from the truck lists sent in this chat
    unknown = [x for x in command["labels"] if not (deal and _by_label(deal, x))]
    if unknown:
        await _tell(phone, "No call has that label in this chat, skipped: " + ", ".join(unknown), chat)
    picked = list(command["numbers"]) + [_by_label(deal, x)["number"] for x in command["labels"] if deal and _by_label(deal, x)]
    picked = list(dict.fromkeys(picked))
    mode = command["mode"]
    if mode == "one" or (mode == "again" and picked):
        if not picked:
            await _tell(phone, "That is not a complete mobile number, so no call was requested. "
                               "Example: call 9876543210  or  call 9876543210, 9123456780  or  call T2", chat)
            return done
        numbers = picked
    elif mode == "again":                               # nobody named: the owners to try once more
        numbers = [e["number"] for e in (deal.calls if deal else []) if e.get("status") in RETRY]
        if not numbers:
            await _tell(phone, "Nobody is waiting for another call on this load (no one asked to call later, "
                               "missed the call or was not clear).", chat)
            return done
    elif mode == "best":                                # the second call: the owners who said yes, best first
        numbers = [e["number"] for e in _best(deal) if e.get("terms") != "accepted"] if deal else []
        if not numbers:
            await _tell(phone, "No truck owner has said yes on a call for this load yet, so there is nobody for the "
                               "terms call. Type call all first.", chat)
            return done
    else:                                               # the truck list sent in this chat
        trucks, load = [], None
        for d in reversed(mine):
            for e in reversed(d.log):
                if e.get("role") == "shipper" and e.get("dir") == "out" and not trucks:
                    trucks, load, deal = listed_trucks(e["text"]), d.load.to_dict(), d
        if not trucks:
            await _tell(phone, "I have not sent a list of trucks with phone numbers in this chat yet, so there is "
                               "nobody to call.", chat)
            return done
        answered = {e["number"] for e in deal.calls if e.get("status") in ("yes", "no")}
        numbers = [t["number"] for t in trucks if t["number"] not in answered]
        if not numbers:
            await _tell(phone, "Every owner in the list has already answered (yes or no). Type call again for the "
                               "ones to try once more.", chat)
            return done
    load = companies.apply_defaults(load) if load else load      # e.g. Berger: paint and putty when no goods were given
    items = []
    for n in numbers:
        t = {**listed.get(n, {}), **({k: v for k, v in _entry(deal, n).items() if k in ("name", "truck_no") and v} if deal else {})}
        e = _track(deal, n, t.get("name", ""), t.get("truck_no", ""), stage) if deal else {"number": n}
        items.append({"number": n, "name": t.get("name", ""), "truck_no": t.get("truck_no", ""), "load": load,
                      "stage": stage, "label": e.get("label", "")})
    waiting = call_queue.put(items, requester=ck)
    if deal:
        _save(ck)
    what = (f"{load['origin'].title()} → {load['destination'].title()}, {load['weight_tonnes']:g} t" if load
            else "the demo Pune → Chennai load (you have not posted a load)")
    who = "\n".join(f"{i['label'] + ' · ' if i['label'] else ''}{_who(i)}" for i in items)
    if stage == "book":
        company = (load or {}).get("company", "")
        reads = (f"The agent reads the {company} terms, then asks for a final yes." if companies.second_call_groups(company)
                 else "No terms are recorded for this company, so the agent only asks for a final yes.")
        await _tell(phone, f"Terms call (second call) for {what}, {len(items)} owner(s):\n{who}\n\n{reads} "
                           f"The first to accept books the load. {waiting} waiting, called one by one. Type call stop to cancel.", chat)
        return done
    await _tell(phone, f"Calling for {what}, {len(items)} owner(s):\n{who}\n\n{_rate_note(deal)}"
                       f"I'll tell you after each call what the owner said, and the best ones when all are done. "
                       f"{waiting} waiting, called one by one. Type call stop to cancel.", chat)
    return done


@app.get("/call/next")
async def next_call():
    """Polled by voice/agent/dial_watch.py. Hands each request out once. A price call to an owner who agreed a price on this
    route in the last 90 days carries that price as his ceiling ("owner_cap"): the agent never goes above it."""
    item = call_queue.take()
    if not item:
        return {"number": None}
    from voice.agents import get_agent
    item["agent"] = get_agent(item.get("agent")).name   # which agent phones him: the request's, else TRUCKMATCH_AGENT, else TezzMax
    load = item.get("load") or {}
    cap = None
    if item.get("stage", "call") == "call" and load.get("origin"):
        cap = db.owner_price_cap(item["number"], load["origin"], load["destination"], load.get("weight_tonnes") or 0)
    if cap:
        item["owner_cap"] = cap
        if call_queue._out is not None:
            call_queue._out["owner_cap"] = cap
        phone, chat = _split(call_queue.requester)
        await _tell(phone, f"{item['number']} agreed ₹{cap['last_price']:,.0f} on this route on {cap['agreed_on']} "
                           f"(₹{cap['per_ton']:,.0f} per ton). The most the agent will give him now is ₹{cap['amount']:,.0f}.", chat)
    if call_queue._out is not None:                     # one database row for this call; its result fills it in
        call_queue._out["db_id"] = db.call_started({**item, "requester": call_queue.requester})
    return item


class CallResult(BaseModel):
    number: str
    result: str
    booked: bool = False
    price: float | None = None
    big_truck: int = 0                                  # a flagged truck size (30 ton) the owner named on the call
    asked: float | None = None                          # the price the owner asked, when he did not agree to ours
    noisy: bool = False                                 # background talk / noise on the call: a yes is marked "check"
    ignored_quiet_turns: int = 0                        # quieter voices (people near the owner) that were not taken
    turns: list[dict] = []                              # every line of the call: {"who": "owner" | "agent", "text", "t"}
    duration_secs: float | None = None
    call_id: str = ""
    trace: dict = {}                                    # the whole conversation as the voice laptop recorded it
    late: bool = False                                  # a report that could not be sent at the time: only saved, nothing else
    place: str = ""                                     # the check-in call: the place the driver named (cleaned)
    place_said: str = ""                                # ... and exactly what he said


def _keep_free(r: CallResult, item: dict) -> dict | None:
    """The truck was not free: when and where it will be (what the owner said on the call) is kept, for the
    "trucks likely free soon near X" list when a load is posted."""
    free = (r.trace or {}).get("free")
    if not free or r.booked:
        return None
    ttype = next((t.truck_type for t in co.trucks.values() if t.phone == r.number and getattr(t, "truck_type", "")), "")
    try:
        availability.record(r.number, free, truck_no=item.get("truck_no", ""), name=item.get("name", ""),
                            truck_type=ttype, call_id=r.call_id, load_id=((item.get("load") or {}).get("load_id") or ""))
    except Exception:                                   # never lose the call result over it
        log.exception("could not keep the truck's free time")
    return free


@app.post("/call/result")
async def call_result(r: CallResult):
    if r.late:                                          # an old call reported now: kept, the calls on now are not touched
        db.call_finished(None, r.number, r.result, r.booked, r.price, r.big_truck, r.duration_secs, r.call_id, r.turns,
                         r.trace.get("load") if r.trace else None, r.trace or None)
        _keep_free(r, {"load": (r.trace or {}).get("load") or {}})
        return {"ok": True, "saved": True}
    item = dict(call_queue._out or {})
    requester = call_queue.requester
    if item.get("number") != r.number:                  # the call on record is not this one (e.g. the backend restarted):
        load = (r.trace or {}).get("load") or {}        # its chat is found from the load the report carries
        ck = _load_chat.get(load.get("load_id") or "")
        log.warning("call result for %s does not match the call on record: chat %s", r.number[-4:], "found" if ck else "not found")
        item = {"number": r.number, "load": load, "stage": (r.trace or {}).get("stage", "call")} if load else {}
        requester = ck or requester
    db.call_finished(item.get("db_id"), r.number, r.result, r.booked, r.price, r.big_truck, r.duration_secs, r.call_id,
                     r.turns, item.get("load"), r.trace or None)
    _keep_free(r, item)
    phone, chat = _split(requester)
    stage = item.get("stage", "call")
    if stage == "checkin":                              # the RR agent asked where the driver is: placed on the map
        call_queue.finished(False)
        await _checkin_result(item, r, phone, chat)
        return {"ok": True}
    if stage == "book" and r.booked and item.get("load"):   # a confirmed booking: the RR agent will phone the driver
        asyncio.create_task(_schedule_checkin(item, requester))
    deal = co.deals.get((item.get("load") or {}).get("load_id") or "")
    call_queue.finished(False)                          # the next number may go; who else is still called is decided below
    if deal:                                            # what this owner said, then (all done) the best ones
        text = _note_result(deal, item, r, stage)
    elif r.booked and r.price is None:                  # no load on record (the demo load): only told
        text = f"{r.number} accepted the terms: booking confirmed. {len(call_queue)} call(s) left."
    elif r.booked:
        text = f"{r.number} accepted at ₹{r.price:,.0f}. {len(call_queue)} call(s) left."
    else:
        text = f"{r.number}: {r.result}. {len(call_queue)} call(s) left."
    await _tell(phone, text, chat)
    if deal and _round_over(deal):
        await _tell(phone, _summary(deal, stage), chat)
    if deal and deal.load.load_id in _load_chat:
        _save(_load_chat[deal.load.load_id])
    if r.big_truck and item.get("load"):                # tell the load provider and write the field executive alert
        try:
            L = Load(**{**item["load"], "pickup_date": date.fromisoformat(item["load"]["pickup_date"])})
            companies.alert_if_big_truck(L, r.number, f"{r.big_truck} ton", "call")
            await _tell(phone, companies.big_truck_note(L, r.number, r.big_truck), chat)
        except (TypeError, ValueError, KeyError):
            await _tell(phone, f"A {r.big_truck} ton truck came up on the call with {r.number}. The field executive team is updated.", chat)
    return {"ok": True}


# ------------------------------------------------------------------ the RR agent: check-in calls to confirmed bookings
CHECKINS_ON = os.environ.get("TRUCKMATCH_CHECKINS", "off").strip().lower() == "on"     # phones drivers by itself when due


def _map_line(token: str) -> str:
    return f"[[map:/trip/{token}/map]]"                 # the app draws the map page here


async def _schedule_checkin(item: dict, requester: str) -> None:
    """The terms call booked the load: the road from loading to unloading is worked out and the RR agent's call is set for
    7 hours after loading (a trip under 5 hours: 12 hours after the booking)."""
    import secrets
    phone, chat = _split(requester)
    load = item["load"]
    try:
        route = await asyncio.to_thread(trip.trip_route, load["origin"], load["destination"])
    except ValueError as e:
        await _tell(phone, f"The RR check-in call for {item['number']} is not set: {e}. Send the place as a city name.", chat)
        return
    due = trip.checkin_at(datetime.now(timezone.utc), date.fromisoformat(load["pickup_date"]), route["hours"])
    added = await asyncio.to_thread(db.checkin_add, load["load_id"], item["number"], secrets.token_urlsafe(12), requester, due,
                                    load, route)
    if not added:
        return
    when = due.astimezone(trip.IST).strftime("%d %b, %I:%M %p")
    why = (f"the trip is under {trip.SHORT_TRIP_H} hours: 12 hours after the booking" if route["hours"] < trip.SHORT_TRIP_H
           else f"{trip.CHECKIN_AFTER_LOADING_H} hours after loading")
    note = "" if route["source"] == "road" else " (distance is an estimate: the road service did not answer)"
    await _tell(phone, f"{route['from']} → {route['to']}: {route['km']:.0f} km, {trip.duration_words(route['hours'])} by truck{note}. "
                       f"The RR agent will call {item['number']} on {when} ({why}) and ask where he is.", chat)


async def _checkin_result(item: dict, r: CallResult, phone: str, chat: str) -> None:
    """The driver said where he is: found on the map, placed on the road, and the load provider sees it."""
    load_id = (item.get("load") or {}).get("load_id") or ""
    row = await asyncio.to_thread(db.checkin_for_call, load_id, r.number)
    if not row:
        await _tell(phone, f"{r.number}: check-in call ended ({r.result}).", chat)
        return
    route = row["trip"]
    if not r.place:
        await asyncio.to_thread(db.checkin_result, row["id"], "no_location", "", None, None)
        await _tell(phone, f"{r.number} did not say where he is ({r.result}). The RR agent can call again.", chat)
        return
    here = await asyncio.to_thread(trip.locate, r.place, route)
    remaining = await asyncio.to_thread(trip.remaining_road, here, route) if here.get("found") else None
    await asyncio.to_thread(db.checkin_result, row["id"], "done" if here.get("found") else "no_location", r.place_said or r.place,
                            here, remaining)
    await _tell(phone, f"{r.number} (RR check-in): " + trip.summary_line(route, here) + "\n" + _map_line(row["token"]), chat)


async def _queue_checkin(row: dict) -> bool:
    """The check-in goes to the call queue, for the RR agent only. If RR is switched off nothing is queued: the call waits."""
    from voice.agents import switched_on
    if "rr" not in switched_on():
        log.warning("check-in for %s not queued: the RR agent is switched off (TRUCKMATCH_AGENTS_ON=tezzmax,rr)", row["number"][-4:])
        return False
    call_queue.put([{"number": row["number"], "name": "", "truck_no": "", "load": row["load"], "stage": "checkin",
                     "agent": "rr", "label": ""}], requester=row["chat_key"])
    await asyncio.to_thread(db.checkin_mark, row["id"], "queued")
    return True


async def _checkin_loop() -> None:
    """Every minute: the check-ins whose time has come go to the call queue (one that is more than 6 hours late is dropped)."""
    while True:
        await asyncio.sleep(60)
        try:
            for row in await asyncio.to_thread(db.checkins_due):
                await _queue_checkin(row)
        except Exception:
            log.exception("check-in calls not queued")


@app.on_event("startup")
async def _start_checkins():
    if CHECKINS_ON:
        asyncio.create_task(_checkin_loop())
        log.info("RR check-in calls: on (the drivers of confirmed bookings are phoned when due)")
    else:
        log.info("RR check-in calls: scheduled and listed, but not dialled by themselves (TRUCKMATCH_CHECKINS=on to dial)")


@app.get("/trip/{token}/map", response_class=HTMLResponse)
def trip_map(token: str):
    """The road from loading to unloading, the driver's place and the road still to go. The address is the login."""
    row = db.checkin_by_token(token)
    if not row or not row.get("trip"):
        raise HTTPException(404, "no such map")
    t = row["trip"]
    return trip.map_html(t, row.get("here"), row.get("remaining"), f"{t['from']} → {t['to']}")


@app.get("/checkins")
def my_checkins(request: Request):
    """The RR check-in calls of the logged-in user's bookings: when, to whom, what the driver said, where that is."""
    user = _logged_in(request)
    return db.checkins_of("".join(c for c in user["phone"] if c.isdigit()))


@app.post("/checkins/{checkin_id}/call-now")
async def checkin_call_now(request: Request, checkin_id: int):
    """Phones the driver of this check-in now (the one whose time has not come yet). Only the user who asked for the booking."""
    user = _logged_in(request)
    rows = [c for c in db.checkins_of("".join(ch for ch in user["phone"] if ch.isdigit())) if c["id"] == checkin_id]
    if not rows:
        raise HTTPException(404, "no such check-in")
    row = db._run("SELECT id, number, chat_key, load FROM checkins WHERE id=%s", (checkin_id,), "one")
    if not await _queue_checkin(row):
        raise HTTPException(409, "the RR agent is switched off: start the backend with TRUCKMATCH_AGENTS_ON=tezzmax,rr")
    return {"queued": rows[0]["number"]}


# ------------------------------------------------------------------ what each owner said, and the best ones
RETRY = ("later", "noanswer", "unclear")               # "call again" with no number: these are tried once more
_MARK = {"yes": "✅ YES", "no": "❌ No", "later": "⏰ Call again later", "noanswer": "📵 Did not pick up",
         "unclear": "❓ Not clear", "failed": "⚠️ Call failed", "waiting": "… waiting"}
_RESULT_WORDS = {
    "call_back_later": "asked to call back later", "truck not free now, call again later": "truck not free now, call again later",
    "no_answer_retry": "did not answer", "bad_line_retry": "the line was bad", "not answered": "did not pick up",
    "no answer": "did not pick up", "call did not connect": "the call did not connect", "not_reachable": "not reachable",
    "declined": "said no to the price", "rejected": "said no", "over_cap": "wants more than the price allowed",
    "truck does not match": "his truck is not the size / type needed", "do_not_call": "asked not to be called",
    "wrong_number": "wrong number", "person_requested": "wants to talk to a person",
    "not_understood_person_calls": "could not be understood: a person should call",
    "truck not confirmed: a person calls": "did not confirm his truck size: a person should call",
    "wants_goods_details": "wants to know the goods first: a person should call",
    "hung up before deciding": "hung up before deciding", "terms not accepted: a person calls": "said no to the terms",
    "terms: owner needs a person": "had questions on the terms: a person should call",
    "hung up before the final yes": "hung up before the final yes", "call failed": "the call failed",
}


def _status_of(result: str, booked: bool) -> str:
    r = (result or "").lower()
    if booked:
        return "yes"
    if any(k in r for k in ("no_answer", "not answered", "no answer", "did not connect", "reachable")):
        return "noanswer"
    if any(k in r for k in ("later", "retry")):
        return "later"
    if any(k in r for k in ("declined", "rejected", "over_cap", "does not match", "do_not_call", "wrong_number",
                            "not interested", "not accepted")):
        return "no"
    if any(k in r for k in ("call failed", "not called", "crash")):
        return "failed"
    return "unclear"


def _who(a: dict) -> str:
    return " ".join(x for x in (a.get("name"), f"({a['truck_no']})" if a.get("truck_no") else "", a.get("number") or "") if x)


def _entry(deal, number: str) -> dict:
    return next((e for e in deal.calls if e["number"] == number), {"number": number})


def _by_label(deal, label: str) -> dict | None:
    return next((e for e in deal.calls if e.get("label", "").lower() == label.lower()), None)


def _track(deal, number: str, name: str, truck_no: str, stage: str) -> dict:
    """The owner's line for this load: labelled T1, T2 ... the first time he is called for it."""
    e = next((x for x in deal.calls if x["number"] == number), None)
    if e is None:
        e = {"label": f"T{len(deal.calls) + 1}", "number": number, "status": "waiting"}
        deal.calls.append(e)
    e.update({k: v for k, v in (("name", name), ("truck_no", truck_no)) if v})
    if stage == "book":
        e["terms"] = "waiting"
    elif e.get("status") not in ("yes",):
        e["status"] = "waiting"
    return e


def _best(deal) -> list[dict]:
    """The owners who said yes, best first: the lowest price, then who said it first."""
    yes = [e for e in deal.calls if e.get("status") == "yes"]
    return sorted(yes, key=lambda e: (e.get("price") is None, e.get("price") or 0, e.get("at", "")))


def _owner_words(turns: list[dict]) -> str:
    said = [t.get("text", "").strip() for t in turns or [] if t.get("who") == "owner" and t.get("text", "").strip()]
    return " … ".join(said[-2:])[:160]


def _note_result(deal, item: dict, r, stage: str) -> str:
    """One call is over: what the owner said, in the chat. A second-call yes books the load."""
    e = _track(deal, r.number, item.get("name", ""), item.get("truck_no", ""), "call") if r.number not in {
        x["number"] for x in deal.calls} else _entry(deal, r.number)
    words = _RESULT_WORDS.get(r.result, r.result)
    said = _owner_words(r.turns)
    tail = (f'\nHe said: "{said}"' if said else "")
    free = availability.describe((r.trace or {}).get("free") or {}) if not r.booked else ""
    if free:                                             # truck not free now: when and where it will be (kept for later loads)
        tail = f"\nTruck: {free}." + tail
    if stage == "book":
        if r.booked:
            e["terms"] = "accepted"
            deal.state, deal.booked_truck = "booked", r.number
            deal.price = e.get("price") or deal.price
            dropped = call_queue.drop_load(deal.load.load_id)
            return (f"🎉 Booked: {e.get('label', '')} · {_who(e)} accepted the "
                    f"{deal.load.company + ' ' if deal.load.company else ''}terms. {_route_of(deal.load)} is marked booked"
                    + (f" at ₹{deal.price:,.0f}" if deal.price else "") + f". {dropped} remaining call(s) cancelled." + tail)
        e["terms"] = words
        return f"Terms call · {e.get('label', '')} · {_who(e)}: {words}.{tail}\n{_left(deal)}"
    e.update(status=_status_of(r.result, r.booked), result=words, said=said, at=datetime.now().isoformat(timespec="seconds"))
    if r.booked:
        e["price"] = r.price
        words = "said yes" + (f" at ₹{r.price:,.0f}" if r.price else "")
        if r.noisy:                                      # the yes may not be his: our agent confirms it first
            e["check"] = True
            words += (" ⚠ CHECK: noisy call" + (f", {r.ignored_quiet_turns} background voice(s) ignored"
                                                if r.ignored_quiet_turns else "") + ". Confirm this yes before the terms call")
    elif r.asked:                                        # he named his own price, above what we could give
        e["asked"] = r.asked
        rate = deal.load.budget_inr
        words += f" — wants ₹{r.asked:,.0f}" + (f" (₹{r.asked - rate:,.0f} above your rate)" if rate and r.asked > rate else "")
    mark = _MARK[e["status"]]
    shown = mark if words.lower() in mark.lower() else f"{mark} — {words}"
    return f"{e.get('label', '')} · {_who(e)}: {shown}.{tail}\n{_left(deal)}".rstrip()


def _rate_note(deal) -> str:
    """The rate the owners hear on the first call: the user's own, else the market-based opening (agents._open_threads)."""
    if not deal:
        return ""
    if deal.load.budget_inr:
        return (f"Rate told to the owners: ₹{opening_from_rate(deal.load.budget_inr):,.0f} (5% below your rate "
                f"₹{deal.load.budget_inr:,.0f}). If an owner wants more, he is asked his price; up to "
                f"₹{deal.load.budget_inr:,.0f} is taken, never above it. Everything else our agent tells them.\n")
    low, fair, _ = deal.band
    if not low:
        return ""
    offer = round(min(low + 0.25 * (fair - low), deal.ceiling or fair), -2)
    return (f"Rate told to the owners: about ₹{offer:,.0f} (market rate; no rate given). To set your own, type e.g. "
            f"rate {round(fair, -3):,.0f}.\n")


def _left(deal) -> str:
    n = sum(1 for i in call_queue._items if (i.get("load") or {}).get("load_id") == deal.load.load_id)
    return f"{n} call(s) left for this load." if n else ""


def _round_over(deal) -> bool:
    """No call for this load is waiting or on: time for the summary (not after the load is booked)."""
    lid = deal.load.load_id
    return deal.state != "booked" and not any((i.get("load") or {}).get("load_id") == lid for i in call_queue._items)


def _summary(deal, stage: str) -> str:
    """All the calls are done: the best ones first, and what to type next."""
    route = _route_of(deal.load)
    if stage == "book":
        return (f"Terms calls for {route} are done and nobody accepted yet. Our agent can call them, or type "
                f"confirmed <number> / T<n> for another terms call.")
    line = lambda e: f"{e.get('label', '')} · {_who(e)}" + (f' — "{e["said"]}"' if e.get("said") and e.get("status") != "yes" else "")
    groups = {k: [e for e in deal.calls if e.get("status") == k] for k in ("later", "unclear", "noanswer", "no", "failed")}
    out = [f"All calls for {route} are done ({sum(1 for e in deal.calls if e.get('status') != 'waiting')} called)."]
    best = _best(deal)
    if best:
        out.append("\nBest suited (said yes, lowest price first):\n" + "\n".join(
            f"{i}. {e.get('label', '')} · {_who(e)}" + (f" · ₹{e['price']:,.0f}" if e.get("price") else "")
            + (" ⚠ check (noisy call)" if e.get("check") else "")
            for i, e in enumerate(best, 1)))
    else:
        asks = sorted((e for e in deal.calls if e.get("asked") and e.get("status") != "yes"), key=lambda e: e["asked"])[:3]
        rate = deal.load.budget_inr
        if asks:
            out.append(f"\nNobody agreed at your rate" + (f" ₹{rate:,.0f}" if rate else "") + ". Closest prices they asked:\n"
                       + "\n".join(f"{i}. {e.get('label', '')} · {_who(e)} · ₹{e['asked']:,.0f}"
                                    + (f" (+₹{e['asked'] - rate:,.0f})" if rate and e["asked"] > rate else "")
                                    for i, e in enumerate(asks, 1)))
            out.append(f"\nTo take one: set a higher rate (e.g. rate {asks[0]['asked']:.0f}) and type call "
                       f"{asks[0].get('label', '')}, or our agent calls them.")
        else:
            out.append("\nNobody said yes this time.")
    for k, title in (("later", "Call again later"), ("unclear", "Not clear (a person should call)"),
                     ("noanswer", "Did not pick up"), ("failed", "Call failed")):
        if groups[k]:
            out.append(f"\n{title}:\n" + "\n".join(line(e) for e in groups[k]))
    if groups["no"]:
        out.append(f"\nSaid no: {len(groups['no'])} (" + ", ".join(e.get("label", "") for e in groups["no"]) + ")")
    nxt = ("\nNext: our agent calls the best ones to confirm. Then type who is confirmed, e.g. "
           f"confirmed {best[0].get('label', '')} or confirmed {best[0]['number']} (or book all for everyone who said yes), "
           "and the terms call is made." if best else "")
    if any(groups[k] for k in RETRY):
        nxt += "\nType call again to try the later / not clear / missed ones once more."
    return "\n".join(out) + ("\n" + nxt if nxt else "")


# ------------------------------------------------------------------ registration

def _with_company_info(user: dict) -> dict:
    """What the app needs about companies: the built-ins, the company new chats start with, and each one's form defaults."""
    chosen, explicit = default_company_of(user["phone"])
    user["default_company"], user["default_set"], user["default_companies"] = chosen, explicit, DEFAULT_COMPANIES
    user["company_defaults"] = {c: companies.form_defaults(c) for c in company_choices(user["phone"])}
    user["company_sizes"] = {c: {"options": companies.size_options(c), "note": companies.size_note(c),
                                 "groups": companies.size_groups(c)}
                             for c in company_choices(user["phone"]) if companies.size_options(c)}
    return user


class RegisterBody(BaseModel):
    phone: str
    name: str
    role: str
    company: str = ""
    company2: str = ""
    company3: str = ""


@app.post("/register")
def register(body: RegisterBody):
    phone = parse_phone(body.phone)
    if body.role not in ("load_provider", "vehicle_provider"):
        raise HTTPException(400, "role must be 'load_provider' or 'vehicle_provider'")
    result = reg_user(phone, body.name, body.role, body.company, body.company2, body.company3)
    db.save_user(result)
    result["trial"] = trial_status(phone)
    _with_company_info(result)
    return result


class CompaniesBody(BaseModel):
    company: str = ""
    company2: str = ""
    company3: str = ""


@app.put("/me/companies")
def my_companies(body: CompaniesBody, request: Request):
    """A load provider's companies (up to three): the agent asks which one a load is for before calling."""
    user = authenticate(request.headers.get("authorization", ""))
    if not user:
        raise HTTPException(401, "Invalid or missing token")
    if user["role"] != "load_provider":
        raise HTTPException(400, "Only a load provider has companies to choose from")
    set_companies(user["phone"], body.company, body.company2, body.company3)
    user = authenticate(request.headers.get("authorization", ""))
    user["trial"] = trial_status(user["phone"])
    _with_company_info(user)
    return user


class DefaultCompanyBody(BaseModel):
    company: str = ""


@app.put("/me/default-company")
def my_default_company(body: DefaultCompanyBody, request: Request):
    """The company new chats start with ("set as default" in the load form). Empty: back to the built-in one."""
    user = authenticate(request.headers.get("authorization", ""))
    if not user:
        raise HTTPException(401, "Invalid or missing token")
    if user["role"] != "load_provider":
        raise HTTPException(400, "Only a load provider has companies to choose from")
    if body.company.strip() and not set_default_company(user["phone"], body.company):
        raise HTTPException(400, "That is not one of your companies")
    if not body.company.strip():
        set_default_company(user["phone"], "")                 # cleared: back to the built-in first company
    user = authenticate(request.headers.get("authorization", ""))
    user["trial"] = trial_status(user["phone"])
    _with_company_info(user)
    return user


def _logged_in(request: Request) -> dict:
    user = authenticate(request.headers.get("authorization", ""))
    if not user:
        raise HTTPException(401, "Invalid or missing token")
    return user


# ---------------------------------------------------------------- history from the database (calls, prices, what owners said)
@app.get("/history/route")
def history_route(request: Request, origin: str, destination: str, company: str = ""):
    """What this route cost last time: the latest bookings, the last price and the price per ton (last / average / lowest / highest)."""
    _logged_in(request)
    return db.route_history(origin, destination, company)


@app.get("/history/owner/{number}")
def history_owner(request: Request, number: str):
    """A truck owner's earlier calls and what he said on them (newest first)."""
    _logged_in(request)
    return db.owner_history(number)


@app.get("/calls")
def calls_list(request: Request, load_id: str = "", number: str = "", company: str = "", result: str = "", limit: int = 50):
    _logged_in(request)
    return db.list_calls(load_id, number, company, result, max(1, min(limit, 200)))


@app.get("/calls/summary")
def calls_summary(request: Request, company: str = ""):
    _logged_in(request)
    return db.summary(company)


@app.get("/calls/{call_row}/trace")
def calls_trace(request: Request, call_row: int):
    """The whole recorded conversation of one call: every turn, what was understood, why the agent said each line."""
    _logged_in(request)
    return db.call_trace(call_row) or {}


@app.get("/calls/{call_row}/turns")
def calls_turns(request: Request, call_row: int):
    _logged_in(request)
    return db.call_turns(call_row)


@app.get("/me/chat-history")
def my_chat_history(request: Request, deleted: bool = False):
    """The chats of the logged-in user, kept in the database (deleted ones too if deleted=true)."""
    user = _logged_in(request)
    return db.user_chats(user["phone"], deleted)


@app.get("/me/chat-history/{chat}")
def my_chat_lines(request: Request, chat: str, cleared: bool = False):
    """Every line of one chat of the logged-in user. Only his own: the login decides, not the URL."""
    user = _logged_in(request)
    return db.chat_messages(user["phone"], chat_record.safe_chat(chat), include_cleared=cleared)


@app.get("/me")
def me(request: Request):
    token = request.headers.get("authorization", "")
    user = authenticate(token)
    if not user:
        raise HTTPException(401, "Invalid or missing token")
    db.save_user(user)                                  # the login is kept in the database with its chats
    user["trial"] = trial_status(user["phone"])
    _with_company_info(user)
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
        await ws.send_json({"type": "init", "user": user, "trial": trial, "deals": user_deals,
                            "chats": _chat_list(phone)})

        while True:
            data = await ws.receive_json()
            kind, chat = data.get("type"), chat_record.safe_chat(data.get("chat"))
            if kind in ("clear", "delete"):
                (clear_chat if kind == "clear" else delete_chat)(phone, chat)
                await ws.send_json({"type": "chats", "chats": _chat_list(phone)})
                continue
            if kind == "history":                       # a chat opened: its saved lines
                await ws.send_json({"type": "history", "chat": chat, "lines": chat_record.read_lines(phone, chat)})
                continue
            if kind not in ("message", "form", "repeat"):
                continue
            trial = trial_status(phone)
            if not trial or not trial["active"]:
                await ws.send_json({"type": "error", "chat": chat,
                                    "text": "Your free trial has expired. Please upgrade to continue."})
                continue
            if kind == "message":
                text = str(data.get("text", "")).strip()
                if not text:
                    continue
                result = await _handle_text_ws(phone, text, user["name"], chat)
            elif kind == "form":
                result = await _handle_form_ws(phone, data.get("load") or {}, user["name"], chat)
            else:
                result = await _handle_repeat_ws(phone, str(data.get("load_id") or ""), chat)
            await ws.send_json({"type": "ack", "chat": chat, **result})
            await ws.send_json({"type": "chats", "chats": _chat_list(phone)})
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
