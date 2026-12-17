"""One copy of the app at a time, enforced by a named mutex."""

import ctypes

# Per-session rather than global: two people signed into the same PC each
# get their own overlay, which is the behaviour a per-user app should have.
# A "Global\\" name would have the second user's app refuse to start with no
# window anywhere to explain why.
MUTEX_NAME = "Local\\SpotifyLyricsOverlay.singleton"
ERROR_ALREADY_EXISTS = 183


def claim():
    """Take the name, or return None if another copy already holds it.

    Windows releases a mutex when the owning process dies, however it
    dies, so a crash cannot leave the app permanently unstartable — the
    same property the Mac gets from an flock on an open file.

    The handle is returned so the caller can keep it alive for the life of
    the process. Letting it fall out of scope would not actually release
    the mutex (ctypes hands back a plain integer, not something with a
    destructor), but holding it is what makes the intent legible and what
    lets the caller close it deliberately.
    """
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = kernel32.CreateMutexW(None, True, MUTEX_NAME)
        if not handle:
            # Something is badly wrong with the session, but refusing to
            # start over it would be worse than the double-draw it guards
            # against. Carry on unprotected.
            return True
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return None
        return handle
    except Exception:
        return True
