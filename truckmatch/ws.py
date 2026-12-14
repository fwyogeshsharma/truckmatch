"""WebSocket connection manager.

Keeps a mapping of *phone number → WebSocket* so the delivery layer can push
outbox messages to connected web clients in real time.
"""
from __future__ import annotations

import logging
from typing import Dict

from fastapi import WebSocket

log = logging.getLogger("truckmatch.ws")


class ConnectionManager:
    def __init__(self):
        self.active: Dict[str, WebSocket] = {}

    async def connect(self, phone: str, ws: WebSocket):
        await ws.accept()
        self.active[phone] = ws
        log.info("WS connected: %s", phone)

    def disconnect(self, phone: str):
        self.active.pop(phone, None)
        log.info("WS disconnected: %s", phone)

    async def send_to(self, phone: str, data: dict):
        ws = self.active.get(phone)
        if ws:
            try:
                await ws.send_json(data)
            except Exception:
                self.active.pop(phone, None)

    async def push_messages(self, messages: list):
        """Push a list of Message objects to any connected recipient."""
        for m in messages:
            if m.to:
                await self.send_to(m.to, {
                    "type": "message",
                    "role": m.role,
                    "ref": m.ref,
                    "text": m.text,
                    "at": m.at,
                })
