"""Asking a Mac what Spotify — or Music — is playing.

This is the backend half of `core.player`: the primitives it calls, spelled
the way this system spells them. Every one of them goes through an Apple
Event, which is what makes the Automation permission the single thing that
can stop this app dead, and why the failures here are written down rather
than swallowed.

The interface `core.player` expects, and which `win/player_impl.py`
implements the same way:

    running(name)          is that app open at all
    read(name)             a state dict, or None
    can_control(name)      will the system let us ask
    request_control(name)  provoke the permission prompt, once
    last_error()           why the last read said nothing
    subscribe(callback)    be told, rather than asking
"""

import subprocess
import time

from ..core import safety


SPOTIFY_BUNDLE_ID = "com.spotify.client"
MUSIC_BUNDLE_ID = "com.apple.Music"
SPOTIFY_NOTIFICATION = "com.spotify.client.PlaybackStateChanged"
MUSIC_NOTIFICATION = "com.apple.iTunes.playerInfo"

# The two differ in three places and agree everywhere else: Spotify counts
# a track's length in milliseconds and Music in seconds; Music has no
# artwork URL to hand out, only the picture itself, which is far too much
# to pull through osascript on every track; and Music's broadcast leaves
# out the playback position, so a change there is a signal to go and ask
# rather than an answer in itself.
MUSIC_SCRIPT = '''
tell application "Music"
    if player state is stopped then return "STOPPED"
    set n to name of current track
    set a to artist of current track
    set al to album of current track
    set d to duration of current track
    set p to player position
    set s to player state as string
    return n & "\t" & a & "\t" & al & "\t" & d & "\t" & p & "\t" & s
end tell
'''

# Deliberately does not open with `tell application "System Events"`. That
# needs its own Automation permission on top of Spotify's — two prompts, two
# things that can be denied, and denying the one we only used to ask "is
# Spotify running?" stopped the entire overlay with a -1743 nobody sees. The
# running-application list answers that question without any permission.
SPOTIFY_SCRIPT = '''
tell application "Spotify"
    if player state is stopped then return "STOPPED"
    set n to name of current track
    set a to artist of current track
    set al to album of current track
    set d to duration of current track
    set p to player position
    set s to player state as string
    set art to ""
    try
        set art to artwork url of current track
    end try
    return n & "\t" & a & "\t" & al & "\t" & d & "\t" & p & "\t" & s & "\t" & art
end tell
'''


def get_music_state():
    """What the Music app is playing, or None if that cannot be read."""
    global _last_state_error
    if not music_running():
        _last_state_error = None
        return None
    try:
        result = subprocess.run(
            ["osascript", "-e", MUSIC_SCRIPT],
            capture_output=True, timeout=3,
            encoding="utf-8", errors="replace",
        )
        out = result.stdout.strip()
    except Exception as error:
        _state_failed(f"osascript 를 실행하지 못했습니다: {error}")
        return None

    if not out:
        _state_failed(result.stderr.strip()
                      or "osascript 가 아무 답도 주지 않았습니다")
        return None

    _last_state_error = None
    if out in ("NOT_RUNNING", "STOPPED"):
        return None

    parts = out.split("\t")
    if len(parts) < 6:
        return None
    name, artist, album, duration, position, state = parts[:6]
    try:
        return {
            "name": name,
            "artist": artist,
            "album": album,
            # Music reports seconds where Spotify reports milliseconds.
            "duration": float(duration),
            "position": float(position),
            "playing": state == "playing",
            # No URL exists for it, so the palette falls back to its own.
            "artwork": "",
        }
    except ValueError:
        return None


def can_control_music():
    if not music_running():
        return False
    try:
        result = subprocess.run(
            ["osascript", "-e", 'tell application "Music" to return name'],
            capture_output=True, timeout=5,
            encoding="utf-8", errors="replace",
        )
    except Exception:
        return False
    return result.returncode == 0 and bool(result.stdout.strip())


def state_from_notification(info):
    """Build the same state dict from Spotify's own broadcast.

    Spotify posts every play, pause, seek and track change on the
    distributed notification centre, carrying the whole track with it. That
    is the same answer AppleScript takes ~200ms to fetch, delivered for free
    and the instant it becomes true. Only the artwork URL is missing, so the
    caller fills that in once per track.
    """
    try:
        name = info.get("Name")
        state = info.get("Player State")
        if not name or state is None:
            return None
        return {
            "name": str(name),
            "artist": str(info.get("Artist") or ""),
            "album": str(info.get("Album") or ""),
            "duration": float(info.get("Duration") or 0) / 1000.0,
            "position": float(info.get("Playback Position") or 0.0),
            "playing": str(state) == "Playing",
            "artwork": "",
            "track_id": str(info.get("Track ID") or ""),
        }
    except (TypeError, ValueError):
        return None


# The last reason osascript gave for saying nothing. The poll runs several
# times a second; a reason that has not changed is worth one line, not
# thousands.
_last_state_error = None


def _running(bundle_id):
    from AppKit import NSWorkspace
    return any(
        app.bundleIdentifier() == bundle_id
        for app in NSWorkspace.sharedWorkspace().runningApplications()
    )


def spotify_running():
    """Whether Spotify is open, asked of the app list rather than scripted."""
    return _running(SPOTIFY_BUNDLE_ID)


def music_running():
    return _running(MUSIC_BUNDLE_ID)


def can_control_spotify():
    """Whether macOS will let us ask Spotify anything.

    Answered without a prompt where the system can answer it, and by trying
    the cheapest possible script where it cannot. Something has to be able
    to say yes or no outright: the app's whole failure mode when this is
    refused is silence, and silence is what the tour has to replace.
    """
    if not spotify_running():
        # Nothing to ask, so nothing to report. The tour says "not yet"
        # rather than "refused", which is the honest reading.
        return False
    try:
        result = subprocess.run(
            ["osascript", "-e", 'tell application "Spotify" to return name'],
            capture_output=True, timeout=5,
            encoding="utf-8", errors="replace",
        )
    except Exception:
        return False
    return result.returncode == 0 and bool(result.stdout.strip())


def request_spotify_control():
    """Provoke the system's own Automation prompt, once.

    macOS raises it on the first Apple Event an app sends and never again;
    after that the answer lives in System Settings. Either way the caller
    re-reads `can_control_spotify()` and shows what it finds.
    """
    if not spotify_running():
        try:
            subprocess.run(["open", "-b", SPOTIFY_BUNDLE_ID],
                           capture_output=True, timeout=10)
        except Exception:
            return False
        time.sleep(1.5)
    return can_control_spotify()


def _state_failed(detail):
    """Say why playback state could not be read — once per new reason."""
    global _last_state_error
    detail = " ".join((detail or "").split())
    if detail == _last_state_error:
        return
    _last_state_error = detail
    safety.log(f"[Spotify 상태] {detail}")


def get_spotify_state():
    """What Spotify is playing, or None if that cannot be read.

    Every failure used to come back as a bare None, which the caller cannot
    tell apart from "nothing is playing" — so the one fault that stops the
    whole app dead, macOS refusing the Apple Events permission, produced no
    window, no log line and nothing to go on. The reason gets written down
    now; the return value is unchanged.
    """
    global _last_state_error
    if not spotify_running():
        _last_state_error = None
        return None
    try:
        result = subprocess.run(
            ["osascript", "-e", SPOTIFY_SCRIPT],
            capture_output=True, timeout=3,
            # osascript answers in UTF-8. `text=True` alone decodes with the
            # locale's encoding instead, and an app launched from Finder
            # inherits no LANG at all — Python then falls back to ASCII and
            # the first Korean track name raises. It looked exactly like
            # "nothing is playing": no lyrics, ever, until the app was
            # started from a terminal that happened to set LANG.
            encoding="utf-8", errors="replace",
        )
        out = result.stdout.strip()
    except Exception as error:
        _state_failed(f"osascript 를 실행하지 못했습니다: {error}")
        return None

    if not out:
        # Not a normal answer: "not running" and "stopped" both say so out
        # loud. Silence means osascript never got to ask — a refused
        # permission, or Spotify not answering.
        _state_failed(result.stderr.strip()
                      or "osascript 가 아무 답도 주지 않았습니다")
        return None

    _last_state_error = None
    if out in ("NOT_RUNNING", "STOPPED"):
        return None

    parts = out.split("\t")
    if len(parts) < 6:
        return None
    name, artist, album, duration_ms, position, state = parts[:6]
    artwork = parts[6] if len(parts) > 6 else ""
    try:
        return {
            "name": name,
            "artist": artist,
            "album": album,
            "duration": float(duration_ms) / 1000.0,
            "position": float(position),
            "playing": state == "playing",
            "artwork": artwork,
        }
    except ValueError:
        return None


# ------------------------------------------------------- backend interface
#
# The four functions below are the whole contract with `core.player`. They
# are deliberately thin: everything above them is about this system, and
# everything that reads them is about neither.


def running(name):
    return music_running() if name == "music" else spotify_running()


def read(name):
    return get_music_state() if name == "music" else get_spotify_state()


def can_control(name):
    return can_control_music() if name == "music" else can_control_spotify()


def request_control(name="spotify"):
    if name == "music":
        # Music has no equivalent of opening Spotify by bundle id and
        # waiting: if it is not running there is nothing to ask, and saying
        # "not yet" is more honest than launching somebody's music library.
        return can_control_music()
    return request_spotify_control()


def last_error():
    return _last_state_error


def subscribe(callback):
    """Hear about playback changes instead of asking every five seconds.

    Spotify posts every play, pause, seek and track change on the
    distributed notification centre, carrying the whole track with it —
    the same answer an Apple Event takes ~200ms to fetch, delivered free
    and the instant it becomes true. Music posts too, but leaves the
    playback position out, so its broadcast is a knock on the door rather
    than an answer: `callback("music", None)` means go and ask.
    """
    import objc
    from Foundation import NSDistributedNotificationCenter, NSObject

    class _Listener(NSObject):
        def spotifyChanged_(self, note):
            try:
                state = state_from_notification(note.userInfo() or {})
            except Exception:
                state = None
            callback("spotify", state)

        def musicChanged_(self, note):
            callback("music", None)

    listener = _Listener.alloc().init()
    # Held on the module so the notification centre's unretained reference
    # never outlives the object it points at.
    _listeners.append(listener)

    centre = NSDistributedNotificationCenter.defaultCenter()
    centre.addObserver_selector_name_object_(
        listener, "spotifyChanged:", SPOTIFY_NOTIFICATION, None)
    centre.addObserver_selector_name_object_(
        listener, "musicChanged:", MUSIC_NOTIFICATION, None)


_listeners = []
