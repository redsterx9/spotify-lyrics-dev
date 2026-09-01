"""Where this app is allowed to put things, on whichever system it is on.

Every path the app writes used to be spelled out as a literal in the module
that wanted it — `~/.config/...` in config, `~/Library/Logs` in safety,
`tempfile.gettempdir()` in app. Three different conventions, none of which
mean anything on Windows, and each one a separate thing to remember when a
second platform arrives. They are all asked for here instead.

macOS keeps exactly the locations it already used, so an existing install
finds its settings where it left them; nothing here migrates or moves a
file. Windows gets the locations Windows users and their backup tools
expect: roaming AppData for settings that should follow the user between
machines, local AppData for the caches and logs that should not.
"""

import os
import sys

APP_DIR_NAME = "spotify-lyrics-overlay"
APP_DISPLAY_DIR = "SpotifyLyrics"

WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"


def _windows_dir(env, *fallback):
    """A known Windows folder, or a sane guess if the variable is missing.

    A stripped or service account can be missing APPDATA entirely. Falling
    back on the profile keeps the app starting rather than raising on
    import, which is where these are read.
    """
    base = os.environ.get(env)
    if not base:
        base = os.path.join(os.path.expanduser("~"), *fallback)
    return base


def config_dir():
    """Settings that should survive a reinstall and follow the user."""
    if WINDOWS:
        return os.path.join(
            _windows_dir("APPDATA", "AppData", "Roaming"), APP_DISPLAY_DIR
        )
    return os.path.expanduser(f"~/.config/{APP_DIR_NAME}")


def cache_dir():
    """Things we can lose without the app being any different.

    Translations and album colours land here. On Windows this is
    deliberately Local rather than Roaming: a translation cache does not
    belong in a roaming profile that gets copied at every login.
    """
    if WINDOWS:
        return os.path.join(
            _windows_dir("LOCALAPPDATA", "AppData", "Local"),
            APP_DISPLAY_DIR, "Cache",
        )
    return config_dir()


def log_path():
    """The one file to ask somebody to send when something is wrong."""
    if WINDOWS:
        return os.path.join(
            _windows_dir("LOCALAPPDATA", "AppData", "Local"),
            APP_DISPLAY_DIR, "Logs", "SpotifyLyrics.log",
        )
    return os.path.expanduser("~/Library/Logs/SpotifyLyrics.log")


def temp_dir():
    import tempfile
    return tempfile.gettempdir()


def ensure(path):
    """Make the directory `path` lives in, and say whether it is usable.

    Returning a bool rather than raising: every caller here is on a path
    where the app carries on without the file — a log line goes missing, a
    cache is not written — and none of them should take the app down over
    a read-only home directory.
    """
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        return True
    except OSError:
        return False


def ensure_dir(path):
    try:
        os.makedirs(path, exist_ok=True)
        return True
    except OSError:
        return False
