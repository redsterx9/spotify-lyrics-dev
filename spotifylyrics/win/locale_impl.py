"""What languages this PC is set to, best first."""

import ctypes
from ctypes import wintypes


def preferred_languages():
    """BCP-47 tags in the user's own order of preference.

    `GetUserPreferredUILanguages` is the direct counterpart of macOS's
    `NSLocale.preferredLanguages`: a real ordered list the user set, not a
    single locale guessed from the region. Somebody who reads Korean first
    and English second has told Windows exactly that, and this is where it
    says so.

    Called twice, which is the documented shape of this API: once with a
    null buffer to learn how long the answer is, once to get it. The result
    is a double-null-terminated block of null-separated strings.
    """
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        MUI_LANGUAGE_NAME = 0x8
        count = wintypes.ULONG()
        size = wintypes.ULONG()
        if not kernel32.GetUserPreferredUILanguages(
            MUI_LANGUAGE_NAME, ctypes.byref(count), None, ctypes.byref(size)
        ):
            return _fallback()
        buffer = ctypes.create_unicode_buffer(size.value)
        if not kernel32.GetUserPreferredUILanguages(
            MUI_LANGUAGE_NAME, ctypes.byref(count), buffer, ctypes.byref(size)
        ):
            return _fallback()
        # The buffer is "ko-KR\0en-US\0\0"; splitting on the separator and
        # dropping the empties is the whole parse.
        raw = buffer[:size.value]
        return [tag for tag in raw.split("\x00") if tag]
    except Exception:
        return _fallback()


def _fallback():
    """When the API is unavailable, ask Python's own view of the locale.

    Not as good — it is one language rather than a ranked list, and it
    follows the *format* locale rather than the display language — but it
    is the difference between the app opening in something plausible and
    the app opening in English for a Korean user.
    """
    import locale
    try:
        tag = locale.getlocale()[0] or locale.getdefaultlocale()[0]
    except Exception:
        tag = None
    return [tag.replace("_", "-")] if tag else []
