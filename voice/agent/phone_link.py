"""Press the buttons in Windows Phone Link: dial one number, hang up.

    python -m voice.agent.phone_link <number>     show what Phone Link offers for this number (presses nothing)

The Call button is pressed only when the Phone Link window shows exactly the requested number.
"""
import os
import re
import sys
import time

from loguru import logger

CALL_NAMES = ("call", "dial")
END_NAMES = ("end call", "end", "hang up")


def _window():
    from pywinauto import Desktop
    return Desktop(backend="uia").window(title_re=r".*Phone Link.*")


def _button(win, names):
    for b in win.descendants(control_type="Button"):
        if b.window_text().strip().lower() in names and b.is_enabled() and b.is_visible():
            return b
    return None


def _shows(win, number: str) -> bool:
    want = number[-10:]
    for c in win.descendants():
        if c.element_info.control_type in ("Edit", "Text"):
            values = [c.window_text()]
            if c.element_info.control_type == "Edit":
                values.append(str(c.legacy_properties().get("Value", "")))
            if any(re.sub(r"\D", "", v) in (want, "91" + want) for v in values):
                return True
    return False


def dial(number: str, timeout: float = 20.0) -> bool:
    """Open the number in Phone Link and press Call. False: not pressed (the person presses it)."""
    os.startfile(f"tel:{number}")
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        time.sleep(1.0)
        try:
            win = _window()
            button = _button(win, CALL_NAMES)
            if button and _shows(win, number):
                button.click_input()
                return True
        except Exception as e:                       # window not there yet, pywinauto missing, ...
            logger.debug(f"Phone Link not ready: {e!r}")
    return False


def hang_up() -> bool:
    try:
        button = _button(_window(), END_NAMES)
        if button:
            button.click_input()
            return True
    except Exception as e:
        logger.warning(f"could not press End call: {e!r}")
    return False


if __name__ == "__main__":
    os.startfile(f"tel:{sys.argv[1]}")
    time.sleep(5)
    w = _window()
    print("number shown:", _shows(w, sys.argv[1]))
    for c in w.descendants():
        if c.element_info.control_type in ("Button", "Edit", "Text") and c.window_text().strip():
            print(c.element_info.control_type, "|", c.window_text(), "|", c.element_info.automation_id)
