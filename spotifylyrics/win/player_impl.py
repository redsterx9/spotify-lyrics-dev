"""Asking Windows what is playing, through the system's own now-playing service.

There is no Windows counterpart to the Apple Event the Mac sends Spotify.
Spotify's Windows client exposes no scripting interface at all, and the
things that look like alternatives are not:

  the window title  gives "Artist - Title" and nothing else. No position,
                    no duration, no reliable paused/playing. Time-synced
                    lyrics are the entire product, so a source with no
                    playhead is not a source.
  the Web API       needs an OAuth login and a network round trip per poll,
                    and still refuses to say where the playhead is for
                    free-tier accounts.

What Windows does have is GSMTC — the service behind the volume flyout and
the media keys, which every well-behaved media app on the system reports
into. It gives title, artist, album, duration, position, play state, the
album thumbnail, *and* an event when any of them change. That is a closer
match to what this app needs than the Mac route it replaces: the Music app
on macOS hands out no artwork at all, and here both players do.

One wrinkle worth knowing about. GSMTC's position is not a live clock — it
is a value plus the moment it was taken, updated when something happens
rather than continuously. Read naively it can be many seconds stale, which
for synced lyrics is the difference between working and not. It is
extrapolated below against `last_updated_time`, and the controller's own
playhead smoothing then rides on top of that exactly as it does on a Mac.
"""

import asyncio
import hashlib
import os
import threading

from ..core import paths, safety

# Which app a session belongs to, from the identifier it registers under.
# Spotify ships both a plain desktop build and a Store build; Apple Music
# ships as a Store app and iTunes still exists. Spotify is tested first
# because the Store build's identifier contains the word "Music" and would
# otherwise be filed as the wrong player.
_SPOTIFY_MARKS = ("spotify",)
_MUSIC_MARKS = ("applemusic", "apple.music", "itunes", "apple inc")

ARTWORK_DIR = os.path.join(paths.cache_dir(), "artwork")
# Thumbnails are small and there are only so many songs anybody plays, but
# an unbounded directory in AppData is still somebody's disk.
ARTWORK_KEEP = 120

_last_state_error = None
_missing_reported = False


# --------------------------------------------------------------- WinRT setup

def _import_media():
    """The GSMTC namespace, under whichever package name is installed.

    Microsoft's Python projection has shipped as `winsdk` and, more
    recently, as split `winrt-*` namespace packages. Both expose the same
    types at the same path, so trying each in turn costs one failed import
    and means the app works against whichever one the machine has.
    """
    for package in ("winsdk.windows.media.control",
                    "winrt.windows.media.control"):
        try:
            return __import__(package, fromlist=["x"])
        except ImportError:
            continue
    return None


def _import_streams():
    for package in ("winsdk.windows.storage.streams",
                    "winrt.windows.storage.streams"):
        try:
            return __import__(package, fromlist=["x"])
        except ImportError:
            continue
    return None


_media = _import_media()
_streams = _import_streams()


def available():
    """Whether the now-playing service can be reached at all."""
    return _media is not None


# A single event loop on a thread of its own. Every GSMTC call is
# asynchronous, and the alternative — `asyncio.run` per call — builds and
# tears down a loop several times a second on the poll thread, which is
# both slower and a good way to end up with two loops fighting over the
# same apartment.
_loop = None
_loop_lock = threading.Lock()


def _get_loop():
    global _loop
    with _loop_lock:
        if _loop is not None and not _loop.is_closed():
            return _loop
        loop = asyncio.new_event_loop()

        def spin():
            asyncio.set_event_loop(loop)
            loop.run_forever()

        threading.Thread(target=spin, daemon=True,
                         name="gsmtc-loop").start()
        _loop = loop
        return loop


def _await(coro, timeout=3.0):
    """Run one awaitable on the shared loop and wait for its answer.

    Timed rather than open-ended: a wedged media app must cost one poll,
    not the thread. The Mac path bounds its osascript the same way and for
    the same reason.
    """
    future = asyncio.run_coroutine_threadsafe(coro, _get_loop())
    return future.result(timeout)


# ------------------------------------------------------------------ sessions

_manager = None


def _get_manager():
    """The session manager, fetched once and kept.

    Asking for it is itself asynchronous and not cheap, and the object
    stays valid as sessions come and go — it is the thing that *reports*
    them coming and going.
    """
    global _manager
    if _manager is not None:
        return _manager
    if _media is None:
        _report_missing()
        return None
    try:
        _manager = _await(
            _media.GlobalSystemMediaTransportControlsSessionManager
            .request_async()
        )
    except Exception as error:
        _state_failed(f"재생 정보 서비스를 열지 못했습니다: {error}")
        return None
    return _manager


def _player_of(session):
    """Which of our two players this session belongs to, or None."""
    try:
        ident = (session.source_app_user_model_id or "").lower()
    except Exception:
        return None
    if any(mark in ident for mark in _SPOTIFY_MARKS):
        return "spotify"
    if any(mark in ident for mark in _MUSIC_MARKS):
        return "music"
    return None


def _sessions():
    manager = _get_manager()
    if manager is None:
        return []
    try:
        return list(manager.get_sessions() or [])
    except Exception as error:
        _state_failed(f"재생 세션을 읽지 못했습니다: {error}")
        return []


def _session_for(name):
    for session in _sessions():
        if _player_of(session) == name:
            return session
    return None


# -------------------------------------------------------------------- state

def _playback_status(session):
    """4 is PLAYING in the GSMTC enum; anything else is not."""
    info = session.get_playback_info()
    status = info.playback_status
    return int(getattr(status, "value", status))


PLAYING = 4
STOPPED = 2
CLOSED = 0


def _timeline(session, playing):
    """Position and duration in seconds, with the position brought up to date.

    `position` is whatever it was when `last_updated_time` was stamped. For
    a paused track that is the truth. For a playing one it is the past, and
    how far in the past depends on how long ago the app last had something
    to say — which for Spotify can be the whole length of the track.
    """
    props = session.get_timeline_properties()
    position = _seconds(props.position)
    duration = _seconds(props.end_time) - _seconds(props.start_time)

    if playing:
        stamped = props.last_updated_time
        drift = _age(stamped)
        if drift is not None and 0 <= drift < 3600:
            position += drift
    if duration > 0:
        position = max(0.0, min(position, duration))
    return position, max(duration, 0.0)


def _seconds(value):
    """A WinRT TimeSpan as float seconds.

    The projection hands these back as `datetime.timedelta`, but older
    builds hand back an object with a `.duration` in 100ns ticks, so both
    are accepted rather than assumed.
    """
    if value is None:
        return 0.0
    total = getattr(value, "total_seconds", None)
    if total is not None:
        return float(total())
    ticks = getattr(value, "duration", None)
    if ticks is not None:
        return float(ticks) / 1e7
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _age(stamp):
    """How long ago `stamp` was, in seconds, or None if it cannot be read."""
    if stamp is None:
        return None
    try:
        import datetime
        now = datetime.datetime.now(datetime.timezone.utc)
        when = stamp
        if when.tzinfo is None:
            when = when.replace(tzinfo=datetime.timezone.utc)
        return (now - when).total_seconds()
    except Exception:
        return None


def _properties(session):
    return _await(session.try_get_media_properties_async())


def read(name):
    """What `name` is playing, or None if that cannot be read.

    The dict is the one `core.player` documents, and is deliberately the
    same shape the Mac backend returns — including `artwork`, which here is
    a path on disk rather than a URL because that is what the system gives
    us. `core.colors.album_colors` takes either.
    """
    global _last_state_error
    if _media is None:
        _report_missing()
        return None

    session = _session_for(name)
    if session is None:
        # Not running, or running and telling the system nothing. Either
        # way there is nothing wrong to report — the same silence the Mac
        # backend keeps when Spotify is closed.
        _last_state_error = None
        return None

    try:
        status = _playback_status(session)
        if status in (CLOSED, STOPPED):
            _last_state_error = None
            return None

        playing = status == PLAYING
        position, duration = _timeline(session, playing)
        props = _properties(session)

        title = str(props.title or "")
        if not title:
            # A session with no title is a media app that has registered
            # but has nothing loaded — an ad, a podcast chapter break, a
            # browser tab that owns the media keys. Not something to draw.
            _last_state_error = None
            return None

        _last_state_error = None
        return {
            "name": title,
            "artist": str(props.artist or props.album_artist or ""),
            "album": str(props.album_title or ""),
            "duration": duration,
            "position": position,
            "playing": playing,
            "artwork": _artwork(props, title),
        }
    except Exception as error:
        _state_failed(f"재생 정보를 읽지 못했습니다: {error}")
        return None


# ------------------------------------------------------------------ artwork

_artwork_cache = {}


def _artwork(props, title):
    """The album thumbnail, written to the cache, as a path — or "".

    Windows hands over the picture itself rather than a URL, which is the
    opposite of the Mac's Spotify route and the same as its Music route.
    Since the colour extractor needs a picture either way, saving it once
    per track and handing over the path costs one small file and gives both
    Windows players the album colouring that the Mac's Music app never had.
    """
    reference = getattr(props, "thumbnail", None)
    if reference is None:
        return ""

    key = hashlib.md5(
        f"{props.artist}␟{title}␟{props.album_title}"
        .encode("utf-8")
    ).hexdigest()
    hit = _artwork_cache.get(key)
    if hit is not None:
        return hit

    path = os.path.join(ARTWORK_DIR, f"{key}.img")
    if os.path.exists(path):
        _artwork_cache[key] = path
        return path

    try:
        data = _read_thumbnail(reference)
    except Exception as error:
        safety.log(f"[앨범 아트] 읽지 못했습니다: {error}")
        data = None
    if not data:
        _artwork_cache[key] = ""
        return ""

    try:
        paths.ensure_dir(ARTWORK_DIR)
        # Written beside and moved into place, so a half-written file is
        # never handed to the colour extractor.
        temp = path + ".part"
        with open(temp, "wb") as fh:
            fh.write(data)
        os.replace(temp, path)
        _prune_artwork()
    except OSError as error:
        safety.log(f"[앨범 아트] 저장하지 못했습니다: {error}")
        _artwork_cache[key] = ""
        return ""

    _artwork_cache[key] = path
    return path


def _read_thumbnail(reference):
    """Pull the bytes out of a WinRT stream reference."""
    if _streams is None:
        return None
    stream = _await(reference.open_read_async())
    size = int(stream.size)
    if size <= 0 or size > 8 * 1024 * 1024:
        return None
    buffer = _streams.Buffer(size)
    _await(stream.read_async(buffer, size, _streams.InputStreamOptions.NONE))
    try:
        reader = _streams.DataReader.from_buffer(buffer)
        return bytes(reader.read_bytes(buffer.length))
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _prune_artwork():
    """Keep the newest few, drop the rest. Best effort, never fatal."""
    try:
        entries = [
            os.path.join(ARTWORK_DIR, n) for n in os.listdir(ARTWORK_DIR)
            if n.endswith(".img")
        ]
        if len(entries) <= ARTWORK_KEEP:
            return
        entries.sort(key=os.path.getmtime, reverse=True)
        for stale in entries[ARTWORK_KEEP:]:
            try:
                os.remove(stale)
            except OSError:
                pass
    except OSError:
        pass


# ------------------------------------------------------- backend interface

def running(name):
    """Whether that player is open and reporting to the system.

    Deliberately not a process scan. What matters to this app is not
    whether an executable exists in the task list but whether there is
    something to read, and a Spotify that has registered a media session is
    exactly that. It also means the Store build and the desktop build
    answer the same way without either being named.
    """
    return _session_for(name) is not None


def can_control(name):
    """Whether we are able to read that player.

    Windows asks nobody's permission for this — the now-playing service is
    public, and there is no counterpart to the Automation prompt macOS
    raises. So the honest answer is simply whether the plumbing is there
    and the app is reporting: no dialog to send anybody to, and no
    pretending there is one.
    """
    if _media is None:
        return False
    return _session_for(name) is not None


def request_control(name="spotify"):
    """Nothing to ask for; look again and report what is true."""
    return can_control(name)


def last_error():
    return _last_state_error


def _state_failed(detail):
    """Say why playback state could not be read — once per new reason."""
    global _last_state_error
    detail = " ".join((detail or "").split())
    if detail == _last_state_error:
        return
    _last_state_error = detail
    safety.log(f"[재생 상태] {detail}")


def _report_missing():
    """The one failure that stops this app dead on Windows, said out loud.

    Without the projection there is no now-playing service, no playhead and
    therefore no lyrics — and the way it fails without this is an empty
    screen, which is indistinguishable from nothing being played. A build
    from source on a machine that never installed the dependency looked
    exactly like a broken app.
    """
    global _missing_reported
    if not _missing_reported:
        _missing_reported = True
        safety.log("[재생 상태] Windows 재생 정보 라이브러리(winsdk)가 "
                   "없습니다. `pip install winsdk` 후 다시 실행해 주세요.")
    _state_failed("Windows 재생 정보 라이브러리(winsdk)가 설치되어 있지 "
                  "않습니다")


# -------------------------------------------------------------- change feed

_handlers = []
_subscribed = False


def subscribe(callback):
    """Hear about playback changes instead of asking every few seconds.

    GSMTC's events are the counterpart of Spotify's distributed
    notification on macOS, and they arrive for the same reasons: a track
    change, a play, a pause, a seek. They do not carry the new state with
    them, so — like the Mac's Music notification, and unlike its Spotify
    one — this is a knock on the door rather than an answer. The callback
    is handed None and the controller goes and asks.

    Handlers fire on a WinRT thread pool thread. Everything downstream of
    the callback either hops to the UI thread itself or only touches the
    poll's own state, which is what makes that safe.
    """
    global _subscribed
    if _subscribed or _media is None:
        return
    manager = _get_manager()
    if manager is None:
        return

    def wake(*_args):
        try:
            callback(None, None)
        except Exception:
            pass

    def attach(session):
        if session is None:
            return
        for add in ("add_media_properties_changed",
                    "add_playback_info_changed",
                    "add_timeline_properties_changed"):
            adder = getattr(session, add, None)
            if adder is None:
                continue
            try:
                # The token is kept only so the handler object stays
                # referenced; WinRT holds a weak reference and a garbage
                # collected handler simply stops being called, which shows
                # up as the app going quiet after a few minutes.
                _handlers.append((adder(wake), wake))
            except Exception:
                pass

    def on_sessions_changed(*_args):
        for session in _sessions():
            attach(session)
        wake()

    try:
        _handlers.append(
            (manager.add_sessions_changed(on_sessions_changed),
             on_sessions_changed)
        )
    except Exception:
        pass
    on_sessions_changed()
    _subscribed = True
