"""Press the buttons in Windows Phone Link: dial one number, hang up.

    python -m voice.agent.phone_link <number>     open the number, check it, close it again (does not call)

Opening a number makes Phone Link show a small "Call on PC" window with that number and a green Call button. The button
and the number are read by their exact names through Windows (UI Automation), not from pixels: this works wherever
the window is on the screen, also behind other windows. Call is pressed only for the requested number.
"""
import os
import re
import sys
import time

from loguru import logger

# The "Call on PC" window (seen 21 Dec 2026). Never use the main window's "Call" buttons: one of them
# (CallLogDialButton) redials whoever is selected in the call history.
CONFIRM_BUTTON, CONFIRM_NUMBER = "DialConfirmationDialButton", "DialConfirmationDisplayName"
END_BUTTON = "MiniEndButton"              # red End button, same window, once the call is on


def _windows() -> list:
    """Every Phone Link window: the main one, and the small one it opens during a call."""
    import psutil
    from pywinauto import Desktop
    out = []
    for w in Desktop(backend="uia").windows():
        try:
            if psutil.Process(w.element_info.process_id).name().lower() == "phoneexperiencehost.exe":
                out.append(w)
        except Exception:                            # window or process just went away
            continue
    return out


def _buttons(win) -> dict:
    return {b.element_info.automation_id: b for b in win.descendants(control_type="Button")}


def _end_button():
    return next((b[END_BUTTON] for b in map(_buttons, _windows()) if END_BUTTON in b), None)


def in_call() -> bool:
    """Phone Link's "Call on PC" window is open: dialling, ringing or talking."""
    return _end_button() is not None


def same_number(shown: str, number: str) -> bool:
    return re.sub(r"\D", "", shown or "") in (number[-10:], "91" + number[-10:], "0" + number[-10:])


def _confirm() -> tuple:
    """(window, green Call button, what it says it will call), or (None, None, "") when it is not open."""
    for w in _windows():
        b = _buttons(w)
        if CONFIRM_BUTTON in b:
            name = next((t.window_text() for t in w.descendants(control_type="Text")
                         if t.element_info.automation_id == CONFIRM_NUMBER), "")
            return w, b[CONFIRM_BUTTON], name
    return None, None, ""


def _close_confirm():
    w, _, _ = _confirm()
    if w is not None:
        _buttons(w)["CloseButton"].invoke()
        time.sleep(0.5)


def may_call(shown: str, number: str) -> bool:
    """A number must be the requested one. A name without digits is a saved contact: the window was opened by us
    for this number (an older one is closed first), so it is that number's contact."""
    return same_number(shown, number) if re.search(r"\d", shown) else bool(shown.strip())


def dial(number: str, timeout: float = 20.0) -> bool:
    """Call the number. True: Phone Link is calling it. False: not done (the person presses Call)."""
    shown, pressed = "", False
    try:
        if in_call():
            logger.warning("Phone Link is already on a call: not dialling")
            return False
        _close_confirm()                             # left over from an earlier number
        os.startfile(f"tel:{number}")
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            time.sleep(0.4)
            if in_call():
                return True
            if not pressed:                          # once only
                _, button, shown = _confirm()
                if button is not None and button.is_enabled() and may_call(shown, number):
                    button.invoke()
                    pressed = True
        logger.warning("Call was pressed but no call started" if pressed else
                       f"Call not pressed: Phone Link offered {'another number' if shown else 'no number'}")
    except Exception as e:                           # package missing, window closed meanwhile, ...
        logger.warning(f"could not dial: {e!r}")
    return False


def hang_up() -> bool:
    try:
        button = _end_button()
        if button is not None:
            button.invoke()
            return True
        logger.warning("no End button: the call is already over, or Phone Link looks different")
    except Exception as e:
        logger.warning(f"could not press End: {e!r}")
    return False


def hang_up_if_on() -> bool:
    """End the call if there is one; quiet when there is none."""
    try:
        return in_call() and hang_up()
    except Exception as e:
        logger.warning(f"could not look for the End button: {e!r}")
        return False


if __name__ == "__main__":
    if in_call():
        sys.exit("a call is on: not testing")
    _close_confirm()
    os.startfile(f"tel:{sys.argv[1]}")
    t = time.monotonic()
    while time.monotonic() - t < 12:
        time.sleep(0.4)
        _, green, shown = _confirm()
        if green is not None:
            print(f"found after {time.monotonic() - t:.1f} s | Call button on: {green.is_enabled()} | right number: "
                  f"{same_number(shown, sys.argv[1])} | would call: {may_call(shown, sys.argv[1])} (not pressed)")
            _close_confirm()
            break
    else:
        print("NOT FOUND")
