"""Which set of platform services this run is using.

One import decides it, and everything else asks here rather than testing
`sys.platform` at the point of use. The alternative — a platform check
beside every call — is how a port ends up with the two systems interleaved
line by line and neither of them readable.

Backends are imported lazily. Importing `spotifylyrics.mac` pulls in the
whole of PyObjC, and importing `spotifylyrics.win` pulls in ctypes bindings
that only resolve against real Windows DLLs; neither survives being
imported on the other system, and the shared modules must import on both
so the tests can run anywhere.
"""

import sys

WINDOWS = sys.platform == "win32"
MACOS = sys.platform == "darwin"

_cache = {}


def name():
    if WINDOWS:
        return "windows"
    if MACOS:
        return "macos"
    return sys.platform


def _load(module):
    """Import one platform module by its short name, once."""
    if module in _cache:
        return _cache[module]
    package = "spotifylyrics.win" if WINDOWS else "spotifylyrics.mac"
    imported = __import__(f"{package}.{module}", fromlist=[module])
    _cache[module] = imported
    return imported


def locale():
    """`preferred_languages()` — the user's language list, best first."""
    return _load("locale_impl")


def player():
    """The backend that answers what is playing right now."""
    return _load("player_impl")


def backdrop():
    """Screen brightness sampling behind the overlay."""
    return _load("backdrop_impl")


def launcher():
    """Start-at-login."""
    return _load("launcher_impl")


def updates():
    """Signature verification and installation of a downloaded build."""
    return _load("updates_impl")


def instance():
    """The single-instance claim."""
    return _load("instance_impl")


def ui():
    """Windows, tray/menu bar, timers and the run loop."""
    return _load("ui")


def reset_for_tests():
    _cache.clear()
