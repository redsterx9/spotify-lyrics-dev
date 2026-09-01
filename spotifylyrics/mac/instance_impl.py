"""One copy of the app at a time, enforced by the filesystem."""

import os

from ..core import paths


def claim():
    """Hold an exclusive lock so a second copy exits instead of double-drawing.

    The lock is released by the OS when the process dies, so a crash cannot
    leave the app permanently unstartable. Returns the open handle to keep
    alive, or None when somebody else already holds it.
    """
    import fcntl

    path = os.path.join(paths.temp_dir(), "spotify-lyrics-overlay.lock")
    handle = open(path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    return handle
