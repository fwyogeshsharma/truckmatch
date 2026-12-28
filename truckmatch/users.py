"""User registration, authentication, and trial-period tracking.

Storage: SQLite at data/users.db (created on first use).
"""
from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "users.db"
TRIAL_DAYS = 90
# Companies every load provider can post loads for, first one is the default. Comma separated; empty: none.
DEFAULT_COMPANIES = [c.strip() for c in os.environ.get("TRUCKMATCH_COMPANIES", "Berger,Raydean,Bajrang Wire").split(",") if c.strip()]
DEFAULT_COMPANY = DEFAULT_COMPANIES[0] if DEFAULT_COMPANIES else ""


def _db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS users (
        phone      TEXT PRIMARY KEY,
        name       TEXT NOT NULL,
        role       TEXT NOT NULL CHECK(role IN ('load_provider', 'vehicle_provider')),
        company    TEXT DEFAULT '',
        registered_at TEXT NOT NULL,
        token      TEXT NOT NULL UNIQUE
    )""")
    have = {r["name"] for r in conn.execute("PRAGMA table_info(users)")}
    for col in ("company2", "company3", "default_company"):  # up to three companies; the one new chats start with
        if col not in have:
            conn.execute(f"ALTER TABLE users ADD COLUMN {col} TEXT DEFAULT ''")
    conn.commit()
    return conn


def companies_of(user: dict | None) -> list[str]:
    """The company names a user gave, in order, without blanks or repeats (at most three)."""
    out: list[str] = []
    for k in ("company", "company2", "company3"):
        c = " ".join(str((user or {}).get(k) or "").split())
        if c and c.lower() not in (x.lower() for x in out):
            out.append(c)
    return out


def register(phone: str, name: str, role: str, company: str = "", company2: str = "", company3: str = "") -> dict:
    """Create or update a user.  Returns ``{phone, name, role, company, company2, company3, token}``."""
    db = _db()
    company, company2, company3 = (" ".join(c.split()) for c in (company, company2, company3))
    existing = db.execute("SELECT token, registered_at FROM users WHERE phone=?", (phone,)).fetchone()
    if existing:
        # Already registered — return the existing token (don't reset trial).
        return {"phone": phone, "name": name, "role": role, "company": company, "company2": company2,
                "company3": company3, "token": existing["token"]}
    token = uuid.uuid4().hex
    now = datetime.utcnow().isoformat(timespec="seconds")
    db.execute("INSERT INTO users (phone, name, role, company, company2, company3, registered_at, token) "
               "VALUES (?,?,?,?,?,?,?,?)", (phone, name, role, company, company2, company3, now, token))
    db.commit()
    return {"phone": phone, "name": name, "role": role, "company": company, "company2": company2,
            "company3": company3, "token": token}


def authenticate(token: str) -> dict | None:
    """Look up a user by session token.  Returns a dict or ``None``."""
    if not token:
        return None
    db = _db()
    row = db.execute("SELECT * FROM users WHERE token=?", (token,)).fetchone()
    return dict(row) if row else None


def trial_status(phone: str) -> dict | None:
    """Return trial info: ``{active, days_remaining, expires_at}``."""
    db = _db()
    row = db.execute("SELECT registered_at FROM users WHERE phone=?", (phone,)).fetchone()
    if not row:
        return None
    reg = datetime.fromisoformat(row["registered_at"])
    expires = reg + timedelta(days=TRIAL_DAYS)
    remaining = (expires - datetime.utcnow()).days
    return {"active": remaining > 0, "days_remaining": max(remaining, 0),
            "expires_at": expires.isoformat(timespec="seconds")}


def company_options(phone: str) -> list[str]:
    """The companies this user registered, for "which company is this load for?"."""
    row = _db().execute("SELECT company, company2, company3 FROM users WHERE phone=?", (phone,)).fetchone()
    return companies_of(dict(row)) if row else []


def set_companies(phone: str, company: str = "", company2: str = "", company3: str = "") -> list[str]:
    """Replace the user's companies (up to three). Returns what is stored, without blanks or repeats."""
    names = companies_of({"company": company, "company2": company2, "company3": company3})
    names += [""] * (3 - len(names))
    db = _db()
    db.execute("UPDATE users SET company=?, company2=?, company3=? WHERE phone=?", (*names, phone))
    db.commit()
    return [n for n in names if n]


def set_default_company(phone: str, company: str) -> str:
    """The company new chats start with ("" clears it). Only a company the user can post for is kept; returns what is stored."""
    company = " ".join((company or "").split())
    pick = next((c for c in company_choices(phone) if c.lower() == company.lower()), "")
    if company and not pick:                           # not one of his companies: nothing changes
        return ""
    db = _db()
    db.execute("UPDATE users SET default_company=? WHERE phone=?", (pick, phone))
    db.commit()
    return pick


def default_company_of(phone: str) -> tuple[str, bool]:
    """(company, chosen). chosen: the user set it (the checkbox in the load form); else the built-in first one."""
    row = _db().execute("SELECT default_company FROM users WHERE phone=?", (phone,)).fetchone()
    mine = (row["default_company"] or "") if row else ""
    pick = next((c for c in company_choices(phone) if c.lower() == mine.lower()), "") if mine else ""
    return (pick, True) if pick else (DEFAULT_COMPANY, False)


def company_choices(phone: str) -> list[str]:
    """What a load can be for: the built-in companies (the default first), then the ones this user registered."""
    out = list(DEFAULT_COMPANIES)
    for c in company_options(phone):
        if c.lower() not in (x.lower() for x in out):
            out.append(c)
    return out
