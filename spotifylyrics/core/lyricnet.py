"""The plumbing under the lyric lookup: one connection, in parallel, remembered.

The old lookup was a cascade. It asked lrclib for an exact match on the
first spelling of the artist, then on the second, then searched for the
first spelling, then the second, then searched for the bare title, then
started on NetEase and did the same thing again, and every one of those
was a fresh TCP connection and a fresh TLS handshake with an eight-second
timeout, taken one at a time. A collaboration with three names in its
credit could spend fifteen requests and the measured worst case was just
under eight seconds of an empty overlay — on a *miss*, which is exactly
when the listener is left looking at nothing.

It also asked again every single time. Put an album on twice and it ran
the whole cascade twice; skip back a track and it ran again. Nothing was
ever written down.

Three changes, all of them here rather than in the matching:

**One session.** Connection pooling and keep-alive, so the second request
to lrclib costs a round trip instead of a handshake, plus a short retry
on the 5xx and 429 replies that search endpoints hand out when they are
busy. Measuring the old code turned up identical queries answering once
with four results and once with none, which is what an un-retried 429
looks like from the inside.

**In parallel.** The queries do not depend on each other — they are
different ways of asking the same question — so they go out together and
the matcher picks from everything that comes back. Asking four ways
concurrently costs what asking once costs, and it is the reason the
matcher can afford to be fussy: it sees the whole field instead of
stopping at the first thing that cleared a threshold.

**Written down.** A small JSON file beside the translation cache, keyed on
the song rather than on the query, so a song that has been looked up once
never goes to the network again — and so a miss is remembered for a few
hours instead of re-running the whole fan-out every time the track comes
round on shuffle.
"""

import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import requests

from . import paths
from .lyricmatch import name_key, title_key

TIMEOUT = 7
MAX_WORKERS = 6

# Lyrics do not change. The only reason to expire a hit at all is that a
# better upload may have appeared for a song that matched something poor.
HIT_TTL = 30 * 24 * 3600
# A miss, on the other hand, is usually somebody uploading the song
# tomorrow. Short enough to pick that up, long enough that a shuffled
# playlist is not re-asking all night.
MISS_TTL = 12 * 3600
CACHE_LIMIT = 3000
CACHE_VERSION = 2

CACHE_PATH = os.path.join(paths.cache_dir(), "lyrics.json")

_session = None
_session_lock = threading.Lock()


def session():
    """The one HTTP session everything here goes through."""
    global _session
    if _session is not None:
        return _session
    with _session_lock:
        if _session is not None:
            return _session
        made = requests.Session()
        try:
            from requests.adapters import HTTPAdapter
            from urllib3.util.retry import Retry
            retry = Retry(
                total=2, connect=2, read=1, backoff_factor=0.4,
                status_forcelist=(429, 500, 502, 503, 504),
                allowed_methods=frozenset(["GET"]),
                raise_on_status=False,
            )
            adapter = HTTPAdapter(pool_connections=4, pool_maxsize=MAX_WORKERS,
                                  max_retries=retry)
            made.mount("https://", adapter)
            made.mount("http://", adapter)
        except Exception:               # pragma: no cover - urllib3 shape
            pass
        _session = made
        return _session


def get_json(url, params=None, headers=None, timeout=TIMEOUT):
    """A GET that answers with parsed JSON, or None for anything else.

    Every caller here treats a failure the same way — that source had
    nothing — so none of them should have to write the try/except.
    """
    try:
        response = session().get(url, params=params, headers=headers,
                                 timeout=timeout)
        if response.status_code != 200:
            return None
        return response.json()
    except Exception:
        return None


def gather(jobs):
    """Run these no-argument callables at once; return what they returned.

    Results come back in the order the jobs were given, with None where
    one raised. Order matters because it is the matcher's last tiebreak:
    the more specific question is asked first and its answers are listed
    first.
    """
    jobs = list(jobs)
    if not jobs:
        return []
    if len(jobs) == 1:
        try:
            return [jobs[0]()]
        except Exception:
            return [None]

    def run(job):
        try:
            return job()
        except Exception:
            return None

    with ThreadPoolExecutor(max_workers=min(len(jobs), MAX_WORKERS)) as pool:
        return list(pool.map(run, jobs))


def race(jobs):
    """The same, but handing each answer over the moment it lands.

    Yields `(index, result)` pairs in the order they finish rather than
    the order they were asked, so a caller that is already satisfied can
    stop reading. Abandoning the generator shuts the pool down without
    waiting on whatever is still in flight — those replies are simply
    dropped, which costs nothing we were going to use and saves the
    listener two seconds of staring at "looking for lyrics".

    This is the difference between asking six questions and *waiting* for
    six answers. A track whose first, most precise query lands a clean
    match is on screen in one round trip; only the hard ones pay for the
    whole fan-out.
    """
    jobs = list(jobs)
    if not jobs:
        return

    def run(index, job):
        try:
            return index, job()
        except Exception:
            return index, None

    pool = ThreadPoolExecutor(max_workers=min(len(jobs), MAX_WORKERS))
    futures = []
    try:
        futures = [pool.submit(run, i, job) for i, job in enumerate(jobs)]
        for future in as_completed(futures):
            try:
                yield future.result()
            except Exception:
                continue
    finally:
        for future in futures:
            future.cancel()
        pool.shutdown(wait=False)


# --------------------------------------------------------------------------
# Remembering
# --------------------------------------------------------------------------

_cache = None
_cache_dirty = False
_cache_lock = threading.Lock()


def cache_key(artist, title, album, duration):
    """One song, however its metadata was spelled this time.

    Keyed on the normalised fields rather than the raw ones, so the same
    track reached from an album and from a playlist — where Spotify may
    hand over "20" one time and "20 - EP" the next — is one entry.
    """
    raw = "\x1f".join((
        name_key(artist), title_key(title), title_key(album),
        str(int(round(duration or 0))),
    ))
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def _load():
    global _cache
    if _cache is not None:
        return _cache
    try:
        with open(CACHE_PATH, encoding="utf-8") as handle:
            stored = json.load(handle)
        _cache = stored if isinstance(stored, dict) else {}
    except Exception:
        _cache = {}
    return _cache


def recall(key):
    """What we found for this song last time, or None to go and look.

    An entry that has outlived its age is treated as absent, and left in
    place — rewriting the file to delete one row is not worth a disk
    write, and the trim in `flush` clears them out eventually.
    """
    with _cache_lock:
        entry = _load().get(key)
    if not isinstance(entry, dict) or entry.get("v") != CACHE_VERSION:
        return None
    age = time.time() - (entry.get("at") or 0)
    ttl = HIT_TTL if entry.get("lines") else MISS_TTL
    if age > ttl:
        return None
    return entry


def remember(key, lines, translated=(), plain_only=False, matched=None,
             credits=None, credits_checked=False):
    """Write down what this song resolved to, including that it did not.

    `credits_checked` is remembered separately from `credits` because an
    empty list and "we never looked" are different answers. The credit
    roll is off by default, and when it is off nothing here goes looking
    for credits — so a song cached with the setting off has to be able to
    say that, or turning the setting on would show nothing for every song
    already in the file.
    """
    global _cache_dirty
    entry = {
        "v": CACHE_VERSION,
        "at": time.time(),
        "lines": [[round(t, 2), text] for t, text in lines],
        "translated": [[round(t, 2), text] for t, text in translated],
        "plain_only": bool(plain_only),
        "matched": matched or {},
        "credits": list(credits or ()),
        "credits_checked": bool(credits_checked),
    }
    with _cache_lock:
        _load()[key] = entry
        _cache_dirty = True
    flush()
    return entry


def entry_lines(entry, field="lines"):
    """A stored entry's timestamps back as the tuples everything else uses."""
    out = []
    for row in (entry.get(field) or []):
        try:
            out.append((float(row[0]), row[1]))
        except (TypeError, ValueError, IndexError):
            continue
    return out


def flush():
    """Write the file out. Cheap when nothing changed."""
    global _cache_dirty
    with _cache_lock:
        if not _cache_dirty or _cache is None:
            return
        cache = _cache
        if len(cache) > CACHE_LIMIT:
            # Nothing here is worth an LRU; the file exists to save a
            # network round trip, and starting over costs one song.
            kept = dict(list(cache.items())[-CACHE_LIMIT // 2:])
            cache.clear()
            cache.update(kept)
        _cache_dirty = False
        payload = dict(cache)
    try:
        paths.ensure(CACHE_PATH)
        tmp = CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(tmp, CACHE_PATH)
    except OSError:
        pass


def forget(artist=None, title=None, album=None, duration=None):
    """Drop one song's entry, or the whole file.

    For the listener who is looking at the wrong lyrics and wants the app
    to go and ask again, and for the doctor in the settings window.
    """
    global _cache, _cache_dirty
    with _cache_lock:
        cache = _load()
        if artist is None and title is None:
            cache.clear()
        else:
            cache.pop(cache_key(artist or "", title or "", album or "",
                                duration or 0), None)
        _cache_dirty = True
    flush()
