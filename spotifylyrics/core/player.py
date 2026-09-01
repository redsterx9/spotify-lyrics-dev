"""Which music app to read, and what it says it is playing.

The *choosing* is the same argument on both systems — the listener may pin
one app, or leave it on auto and let whichever is actually playing win —
so it is written once, here. The *asking* is completely different: macOS
sends Spotify an Apple Event and reads the reply; Windows asks the system's
own now-playing service, which every media app on Windows reports into.
That half sits behind `core.platform.player()`.

Both backends answer with the same dict, which is the whole point of the
seam:

    {"name", "artist", "album", "duration", "position", "playing", "artwork"}

`duration` and `position` are seconds, `artwork` a URL or "" when the app
does not publish one.
"""

from . import platform as _platform

# The two apps this reads. Both exist on both systems now — Apple Music
# ships a Windows client — so the choice means the same thing either way,
# and a listener moving between machines finds the same setting.
PLAYERS = ("spotify", "music")

# What is playing, so the settings window can say whose timing the sync
# dial is about to move. Held here rather than passed around: the window
# and the controller never meet.
_now_playing = None


def _backend():
    return _platform.player()


def set_now_playing(track):
    global _now_playing
    _now_playing = track


def now_playing():
    return _now_playing


def last_state_error():
    """The reason state could not be read, for the doctor to report."""
    try:
        return _backend().last_error()
    except Exception:
        return None


def player_choice():
    """Which app the listener wants read: "spotify", "music", or None."""
    from .config import config
    want = config.get("player")
    if want in PLAYERS:
        return want
    return None


def running(name):
    try:
        return bool(_backend().running(name))
    except Exception:
        return False


def spotify_running():
    return running("spotify")


def music_running():
    return running("music")


def _read_player(name):
    try:
        return _backend().read(name)
    except Exception:
        return None


def active_player():
    """Which app to read now.

    On auto, whichever is playing wins, and Spotify breaks the tie — it is
    the one this app was built around and the only one that reliably hands
    over an artwork URL.
    """
    want = player_choice()
    if want:
        return want
    for name in PLAYERS:
        if running(name):
            state = _read_player(name)
            if state is not None and state["playing"]:
                return name
    if spotify_running():
        return "spotify"
    return "music" if music_running() else "spotify"


def player_running(name=None):
    return running(name or active_player())


def get_player_state():
    """Playback state from whichever app is being read."""
    name = active_player()
    if name == "music":
        return _read_player("music")
    state = _read_player("spotify")
    if state is None and player_choice() is None and music_running():
        # Spotify is open but idle and Music is playing; follow the music.
        return _read_player("music")
    return state


def can_control_player():
    """Whether the app we are reading will answer us."""
    return can_control(active_player())


def can_control(name):
    try:
        return bool(_backend().can_control(name))
    except Exception:
        return False


def can_control_spotify():
    return can_control("spotify")


def can_control_music():
    return can_control("music")


def request_control(name="spotify"):
    """Provoke whatever the system shows before it will let us read.

    macOS raises its Automation prompt on the first Apple Event and never
    again. Windows has no prompt for the now-playing service at all, so its
    backend answers by simply looking — which is the honest reading of
    "can we do this yet".
    """
    try:
        return bool(_backend().request_control(name))
    except Exception:
        return False


def request_spotify_control():
    return request_control("spotify")


def subscribe(callback):
    """Be told when playback changes, instead of asking every few seconds.

    `callback(name, state_or_None)` runs on whatever thread the platform
    delivers on, so callers hop to the UI thread themselves. A backend that
    has nothing to offer here simply never calls back, and the poll in the
    controller carries the app on its own.
    """
    try:
        _backend().subscribe(callback)
    except Exception:
        pass
