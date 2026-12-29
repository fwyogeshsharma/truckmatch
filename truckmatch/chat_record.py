"""Each user's chats, kept so a backend restart does not lose them. The database (truckmatch/db.py) is the main copy;
these files are the backup, used when the database is not running (and when they are newer than it, e.g. it was down).

  logs/chats/<phone>/<chat>.json     the chat's state: title, posting being typed, details still open, its load(s)
  logs/chats/<phone>/<chat>.jsonl    every line of the chat, in and out, one JSON per line

A chat holds one load. "main" is the one chat of WhatsApp and /message (it may hold several loads; the newest counts).
logs/ is git-ignored: these files hold phone numbers and prices.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import date, datetime
from pathlib import Path

from .schemas import Load

log = logging.getLogger("truckmatch")
DIR = Path(os.environ.get("TRUCKMATCH_CHAT_DIR", Path(__file__).resolve().parent.parent / "logs" / "chats"))
KEEP_LOADS = 5            # loads kept per chat ("main" can have several)
LIST_CHATS = 50           # chats shown in the app's list
HISTORY_LINES = 300       # lines sent back when a chat is opened


def _user(phone: str) -> str:
    return "".join(c for c in phone if c.isdigit()) or "unknown"


def safe_chat(chat: str | None) -> str:
    """A chat id from the app, made safe as a file name."""
    return re.sub(r"[^A-Za-z0-9_-]", "", str(chat or ""))[:40] or "main"


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def write_line(phone: str, chat: str, who: str, text: str) -> None:
    """One chat line: who is "user" or "system"."""
    try:
        f = DIR / _user(phone) / f"{safe_chat(chat)}.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        with f.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"at": _now(), "who": who, "text": text}, ensure_ascii=False) + "\n")
        from . import db
        db.save_message(phone, safe_chat(chat), who, text)
    except OSError:
        log.exception("chat line not saved")


def _local(t) -> str:
    """A database time as the files write it: local time, to the second."""
    if isinstance(t, datetime):
        return (t.astimezone() if t.tzinfo else t).replace(tzinfo=None).isoformat(timespec="seconds")
    return str(t or "")


def read_lines(phone: str, chat: str, limit: int = HISTORY_LINES) -> list[dict]:
    """The chat's last lines: from the database, or from the file if the database is off or the file has newer lines."""
    from . import db
    lines = _file_lines(phone, chat, limit)
    if db.available():
        rows = [{"at": _local(r["at"]), "who": r["who"], "text": r["text"]} for r in db.chat_messages(_user(phone), safe_chat(chat), limit)]
        if rows and (not lines or rows[-1]["at"] >= lines[-1].get("at", "")):
            return rows
    return lines


def _file_lines(phone: str, chat: str, limit: int) -> list[dict]:
    f = DIR / _user(phone) / f"{safe_chat(chat)}.jsonl"
    try:
        lines = f.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    out = []
    for x in lines:
        try:
            out.append(json.loads(x))
        except ValueError:
            continue
    return out


def save(phone: str, chat: str, title: str, draft: dict | None, pending: dict | None, deals: list) -> None:
    """The chat's state after a message. deals: the chat's Deal objects, oldest first."""
    f = DIR / _user(phone) / f"{safe_chat(chat)}.json"
    try:
        old = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except (OSError, ValueError):
        old = {}
    rec = {"chat": safe_chat(chat), "title": title, "created": old.get("created") or _now(), "updated": _now(),
           "draft": {**draft, "at": draft["at"].isoformat()} if draft else None,
           "pending": pending,
           "loads": [{"load": d.load.to_dict(), "lang": d.lang, "state": d.state, "price": d.price,
                      "booked_truck": d.booked_truck, "calls": d.calls} for d in deals[-KEEP_LOADS:]]}
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        tmp.replace(f)                                  # never a half-written file
    except OSError:
        log.exception("chat state not saved")
    from . import db
    db.save_chat(phone, safe_chat(chat), title, rec, rec["loads"][-1]["load"] if rec["loads"] else None)


def _read(f: Path) -> dict | None:
    try:
        return _parse(json.loads(f.read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError):
        log.warning("chat state unreadable: %s", f)
        return None


def _parse(rec: dict) -> dict:
    """A saved chat state (file or database) made usable: the half-typed posting's time and the loads as Load objects."""
    rec = json.loads(json.dumps(rec, default=str))              # a copy
    if rec.get("draft"):
        rec["draft"]["at"] = datetime.fromisoformat(rec["draft"]["at"])
    for item in rec.get("loads", []):
        L = dict(item["load"])
        L["pickup_date"] = date.fromisoformat(L["pickup_date"])
        item["load"] = Load(**L)
    return rec


def load_all() -> list[tuple[str, str, dict]]:
    """(phone digits, chat id, saved state) for every chat of every user: from the database, and from the files for
    chats it does not have or has an older state of (it was down)."""
    from . import db
    found: dict[tuple[str, str], dict] = {}
    for f in sorted(DIR.glob("*/*.json")):
        rec = _read(f)
        if rec is not None:
            found[(f.parent.name, f.stem)] = rec
    if db.available():
        for row in db.saved_chats():
            key, state = (row["phone"], row["chat"]), row["state"]
            old = found.get(key)
            if old is not None and str(old.get("updated") or "") > str(state.get("updated") or ""):
                continue                                         # the file is newer
            try:
                found[key] = _parse(state)
            except (ValueError, KeyError, TypeError):
                log.warning("chat state unreadable in the database: %s", key[1])
    return [(phone, chat, rec) for (phone, chat), rec in sorted(found.items())]


def archive(phone: str, chat: str, lines_only: bool = False) -> None:
    """Clear (lines_only) or delete a chat: its files move to logs/chats/<phone>/deleted/, never erased."""
    from . import db
    db.archive_chat(phone, safe_chat(chat), lines_only)
    user, chat = DIR / _user(phone), safe_chat(chat)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for ext in ((".jsonl",) if lines_only else (".jsonl", ".json")):
        f = user / f"{chat}{ext}"
        if f.exists():
            try:
                (user / "deleted").mkdir(parents=True, exist_ok=True)
                f.replace(user / "deleted" / f"{chat}-{stamp}{ext}")
            except OSError:
                log.exception("chat file not moved: %s", f.name)


def list_chats(phone: str) -> list[dict]:
    """The user's chats, newest first: chat id, title, when, and the id of its newest load (database and files together;
    the newer one counts)."""
    from . import db
    found = {c["chat"]: c for c in _file_chats(phone)}
    if db.available():
        for r in db.user_chats(_user(phone)):
            c = {"chat": r["chat"], "title": r["title"] or "New chat", "created": _local(r["created_at"]),
                 "updated": _local(r["updated_at"]), "load_id": r["load_id"]}
            if r["chat"] not in found or c["updated"] >= (found[r["chat"]].get("updated") or ""):
                found[r["chat"]] = c
    out = sorted(found.values(), key=lambda c: c.get("updated") or "", reverse=True)
    return out[:LIST_CHATS]


def _file_chats(phone: str) -> list[dict]:
    out = []
    for f in (DIR / _user(phone)).glob("*.json"):
        try:
            rec = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        loads = rec.get("loads") or []
        out.append({"chat": f.stem, "title": rec.get("title") or "New chat", "created": rec.get("created"),
                    "updated": rec.get("updated"), "load_id": loads[-1]["load"]["load_id"] if loads else None})
    return out
