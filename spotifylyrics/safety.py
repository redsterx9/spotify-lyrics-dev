"""Keeps one bad frame from taking the whole app down.

A timer callback that raises inside PyObjC does not just skip a frame — the
exception unwinds into Objective-C, and depending on where it lands the
timer can stop firing, so the overlay quietly freezes and the only symptom
is that nothing moves any more. Wrapping the callbacks means the worst case
is one lost frame and a line in the log.
"""

import functools
import os
import time
import traceback

LOG_DIR = os.path.expanduser("~/Library/Logs")
LOG_PATH = os.path.join(LOG_DIR, "SpotifyLyrics.log")

_seen = {}
REPEAT_SILENCE = 60.0     # seconds before the same fault is written again


def log(message):
    """Append a line to the log, and never fail doing it."""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_PATH, "a", encoding="utf-8") as handle:
            handle.write(f"{stamp}  {message}\n")
    except OSError:
        pass


def guard(where):
    """Run a callback; if it raises, log it once and carry on.

    The same fault fires thirty times a second when it is in the paint
    path, so identical reports are held back for a minute — a log nobody
    can read is as good as no log.
    """
    def decorate(function):
        @functools.wraps(function)
        def wrapper(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except Exception:
                detail = traceback.format_exc()
                key = (where, detail.rsplit("\n", 2)[-2] if "\n" in detail else detail)
                now = time.monotonic()
                if now - _seen.get(key, -REPEAT_SILENCE) >= REPEAT_SILENCE:
                    _seen[key] = now
                    log(f"[{where}] 예외\n{detail.rstrip()}")
                return None
        return wrapper
    return decorate
