"""The chat command `call <phone number>`: the backend holds the number until the voice laptop picks it up."""
from __future__ import annotations

import re
import time

REQUEST_TTL_SECS = 120          # an old request must never dial later, when nobody expects it
_COMMAND = re.compile(r"""^\s*call\s+["'“‘]?(\+?[\d\s\-]+?)["'”’]?\s*$""", re.I)


def is_call_command(text: str) -> bool:
    return bool(_COMMAND.match(text))


def call_number(text: str) -> str | None:
    """'call 98765 43210' -> '+919876543210'. Only a complete Indian mobile number: never guess or cut digits."""
    m = _COMMAND.match(text)
    if not m:
        return None
    d = re.fullmatch(r"(?:\+?91|0)?([6-9]\d{9})", re.sub(r"[\s\-]", "", m.group(1)))
    return "+91" + d.group(1) if d else None


class CallQueue:
    """One request at a time: a newer command replaces the older one, and each is handed out once."""

    def __init__(self):
        self._pending: tuple[str, float] | None = None

    def put(self, number: str):
        self._pending = (number, time.monotonic())

    def take(self) -> str | None:
        item, self._pending = self._pending, None
        if item and time.monotonic() - item[1] <= REQUEST_TTL_SECS:
            return item[0]
        return None
