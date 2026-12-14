"""Feedback and ratings storage.

Stores per-trip ratings from shippers about truck owners and vice versa.
Ratings are persisted in SQLite (data/ratings.db) and exposed as running
averages that feed back into Truck.rating for matching and scoring.
"""
from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "ratings.db"


def _db() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS ratings (
        id             INTEGER PRIMARY KEY AUTOINCREMENT,
        target_phone   TEXT NOT NULL,
        target_role    TEXT NOT NULL CHECK(target_role IN ('vehicle_provider', 'load_provider')),
        reviewer_phone TEXT NOT NULL,
        deal_id        TEXT DEFAULT '',
        score          INTEGER NOT NULL CHECK(score BETWEEN 1 AND 5),
        comment        TEXT DEFAULT '',
        created_at     TEXT NOT NULL
    )""")
    conn.commit()
    return conn


def add_rating(target_phone: str, target_role: str, reviewer_phone: str,
               score: int, comment: str = "", deal_id: str = "") -> dict:
    """Insert a rating and return it."""
    db = _db()
    now = datetime.utcnow().isoformat(timespec="seconds")
    db.execute(
        "INSERT INTO ratings (target_phone, target_role, reviewer_phone, deal_id, score, comment, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (target_phone, target_role, reviewer_phone, deal_id, score, comment, now),
    )
    db.commit()
    return {"target_phone": target_phone, "target_role": target_role,
            "score": score, "comment": comment, "created_at": now}


def get_average(phone: str) -> dict:
    """Return ``{avg_score, count}`` for a phone number."""
    db = _db()
    row = db.execute(
        "SELECT AVG(score) AS avg_score, COUNT(*) AS count FROM ratings WHERE target_phone=?",
        (phone,),
    ).fetchone()
    avg = round(row["avg_score"], 1) if row["avg_score"] is not None else None
    return {"avg_score": avg, "count": row["count"]}


def get_ratings(phone: str, limit: int = 20) -> list[dict]:
    """Return the most recent ratings for a phone number."""
    db = _db()
    rows = db.execute(
        "SELECT * FROM ratings WHERE target_phone=? ORDER BY created_at DESC LIMIT ?",
        (phone, limit),
    ).fetchall()
    return [dict(r) for r in rows]
