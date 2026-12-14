"""User registration, authentication, and trial-period tracking.

Storage: SQLite at data/users.db (created on first use).
"""
from __future__ import annotations

import sqlite3
import uuid
from datetime import datetime, timedelta
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "users.db"
TRIAL_DAYS = 90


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
    conn.commit()
    return conn


def register(phone: str, name: str, role: str, company: str = "") -> dict:
    """Create or update a user.  Returns ``{phone, name, role, company, token}``."""
    db = _db()
    existing = db.execute("SELECT token, registered_at FROM users WHERE phone=?", (phone,)).fetchone()
    if existing:
        # Already registered — return the existing token (don't reset trial).
        return {"phone": phone, "name": name, "role": role, "company": company,
                "token": existing["token"]}
    token = uuid.uuid4().hex
    now = datetime.utcnow().isoformat(timespec="seconds")
    db.execute("INSERT INTO users (phone, name, role, company, registered_at, token) VALUES (?,?,?,?,?,?)",
               (phone, name, role, company, now, token))
    db.commit()
    return {"phone": phone, "name": name, "role": role, "company": company, "token": token}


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
