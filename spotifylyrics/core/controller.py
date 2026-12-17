"""The part of running the app that is not about windows.

`mac/app.py` is a menu-bar controller and `win/app.py` is a tray
controller, and between them they have to do the same eleven things: keep a
playhead that does not stutter, notice a track change, fetch the words and
then the translation and then the tempo, decide which five lines are on
screen, fold in a brightness reading, and work out whether anything is
wrong enough to interrupt somebody over.

None of that is about windows, and all of it is easy to get subtly
different twice. It is here instead, as plain functions over plain data,
so the two controllers are left holding only the parts that genuinely
differ — a status item against a tray icon, a run loop against a run loop.
"""

import threading
import time

from . import geometry, i18n, lyrics, player, safety, textproc
from .config import config

# Asking the player costs real time, so it happens on a worker and the UI
# interpolates the playhead between answers.
POLL_INTERVAL = 5.0
FRAME_INTERVAL = 0.1
UPDATE_INTERVAL = 60 * 60 * 24          # once a day is plenty
# Lines scroll; a line that slides onto a bright patch should not read the
# old brightness for over a second.
BACKDROP_INTERVAL = 0.6
TRIGGER_INTERVAL = 0.5
# Past this much disagreement we assume a seek rather than poll jitter.
SEEK_THRESHOLD = 1.0
DRIFT_CORRECTION = 0.08
# How often the menu bar or tray is asked to re-read whether anything is wrong.
STATUS_INTERVAL = 2.0
# A track change wants its artwork now rather than in five seconds, so the
# poll speeds up until it arrives. It has to give up eventually: when a
# permission is refused the answer never comes, and the loop used to spin
# for as long as the app was open.
ARTWORK_RETRIES = 6


class Playhead:
    """A steady position built from the clock, nudged toward the player.

    Taking each poll at face value lets the position jitter by a few
    tenths, which skips or repeats a line and makes the scroll stutter.
    """

    def __init__(self):
        self.value = None
        self.last_frame = None

    def reset(self):
        self.value = None

    def advance(self, state, now, taken_at):
        elapsed = now - (self.last_frame or now)
        self.last_frame = now
        target = state["position"] + (now - taken_at)

        if self.value is None or abs(target - self.value) > SEEK_THRESHOLD:
            self.value = target       # first frame, or a real seek
        else:
            self.value += elapsed + (target - self.value) * DRIFT_CORRECTION
        return self.value


def body_lines(entry):
    """The song's own lyrics, without the credit roll on the end."""
    lines = entry["lines"]
    return lines[:entry.get("credit_from", len(lines))]


def sub_lines(entry, count):
    """Every pronunciation and translation the song will draw.

    Written out rather than folded into one comprehension: the version that
    lived inline walked `for i, _ in body`, which unpacks (timestamp, text)
    and so indexed the lists with a float. That raised inside the render
    tick, the guard swallowed it, and the whole tick stopped short of
    drawing anything — for exactly the songs that have a translation, which
    is to say the songs this app exists for.
    """
    if not entry:
        return []
    out = []
    for kind in ("rom", "trans"):
        values = entry.get(kind)
        if not values:
            continue
        out.extend(values[i] for i in range(min(count, len(values))))
    return out


def rows_for(entry, position, track):
    """The five slots to draw, given where the song has got to.

    Returns `(index, rows)`. `index` is which lyric is being sung, and is
    what the overlay compares against to decide whether to scroll or to
    redraw outright.
    """
    lines = entry["lines"] if entry else []
    if not lines:
        return -1, [{} for _ in range(geometry.SLOT_COUNT)]

    # Every lyric file carries its own lead or lag, so the dial that lines
    # it up belongs to the song and not to the listener. One answer for
    # everything meant fixing one track broke the next.
    pos = position + config.sync_offset_for(track)
    idx = -1
    for i, (stamp, _text) in enumerate(lines):
        if stamp <= pos:
            idx = i
        else:
            break

    credit_from = entry.get("credit_from", len(lines))
    rows = []
    for slot in range(geometry.SLOT_COUNT):
        i = idx - geometry.SLOT_CURRENT + slot
        row = {"lyric": lines[i][1] if 0 <= i < len(lines) else ""}
        row["credit"] = 0 <= i < len(lines) and i >= credit_from
        for kind in ("rom", "trans"):
            values = entry[kind]
            row[kind] = values[i] if values and 0 <= i < len(values) else ""
        rows.append(row)
    return idx, rows


def card_rows(state, entry, fetching):
    """What to show when a song has no lyrics.

    This used to be the track name and artist joined by an em dash and set
    at the full lyric size — the biggest thing the overlay can draw, saying
    the least. Somebody reasonably read it as the credits having gone
    wrong.

    It is a small card instead: the title in the album's colours, the
    artist and the reason under it in the flat credit tone. Same shapes the
    credit roll uses at the end of every song, so the overlay is
    recognisably still itself while it has nothing to sing.
    """
    if fetching or entry is None:
        note = i18n.t("가사를 찾는 중...", "Looking for lyrics…")
    elif entry["plain_only"]:
        note = i18n.t("싱크 가사 없음", "No time-synced lyrics")
    else:
        note = i18n.t("가사 없음", "No lyrics found")

    title = f'♪ {state["name"]}'
    artist = state["artist"]
    album = state.get("album") or ""
    under = f"{artist} · {album}" if album and album != state["name"] else artist

    rows = [{} for _ in range(geometry.SLOT_COUNT)]
    rows[geometry.SLOT_CURRENT] = {"lyric": title, "muted": True}
    rows[geometry.SLOT_CURRENT + 1] = {"lyric": under, "credit": True}
    rows[geometry.SLOT_CURRENT - 1] = {"lyric": note, "credit": True}
    return ("__nolyrics__", title, note), [title, under, note], rows


def message_rows(line, detail):
    """Say something in the overlay's own voice, where the words go."""
    rows = [{} for _ in range(geometry.SLOT_COUNT)]
    rows[geometry.SLOT_CURRENT] = {"lyric": line}
    rows[geometry.SLOT_CURRENT + 1] = {"lyric": detail}
    return ("__message__", line), [line, detail], rows


def sub_kinds_for(entry):
    kinds = []
    if entry:
        if entry["rom"]:
            kinds.append("rom")
        if entry["trans"]:
            kinds.append("trans")
    return kinds


def fetch(key, state, cache, in_flight, done=None):
    """Get the words, then the gloss, then the tempo — publishing as we go.

    Three round trips of very different lengths, so the lyrics are put in
    the cache the moment they arrive rather than being held back until the
    translation is ready. The overlay picks up whatever is there on the
    next tick, which is why a song can start scrolling in Japanese and
    grow its Korean underneath it a second later.
    """
    if key in in_flight:
        return
    in_flight.add(key)

    @safety.guard("가사 받아오기")
    def worker():
        lines, plain_only, credit_from, alternates = lyrics.fetch_lyrics(
            state["artist"], state["name"], state["album"], state["duration"],
            show_credits=config.get("show_credits"),
            credit_lang=config.get("target_lang"),
        )
        entry = {"lines": lines, "plain_only": plain_only,
                 "credit_from": credit_from,
                 "trans": None, "rom": None, "bpm": None}
        cache[key] = entry
        in_flight.discard(key)

        if not lines:
            return
        texts = [text for _stamp, text in lines]
        lang = textproc.detect_language(texts)

        rom = None
        known = set(config.get("skip_langs"))
        if config.get("romanize_enabled") and lang not in known:
            rom = textproc.romanize_lines(texts, lang)

        # A bilingual file's second language is a person's translation.
        # Where it is the language we want, it beats anything a machine
        # will produce, so it is used as-is.
        alt = list(alternates) + [""] * (len(lines) - len(alternates))
        supplied = [t for t in alt if t.strip()]
        alt_lang = textproc.detect_language(supplied) if supplied else None

        trans = None
        if config.get("translate_enabled") and lang not in known:
            target = config.get("target_lang")
            if lang != target:
                if alt_lang == target:
                    trans = alt
                else:
                    trans = textproc.translate_lines(
                        texts, target, known,
                        model=config.get("translate_model") or None,
                    )
                if not any(t.strip() for t in trans):
                    trans = None

        entry = dict(entry, trans=trans, rom=rom)
        cache[key] = entry

        if config.get("gradient_flow_bpm"):
            bpm = lyrics.fetch_bpm(
                state["artist"], state["name"], state["duration"])
            if bpm:
                cache[key] = dict(entry, bpm=bpm)
        if done is not None:
            done(key)

    def run():
        try:
            worker()
        finally:
            in_flight.discard(key)

    threading.Thread(target=run, daemon=True).start()


class Poller:
    """The worker that keeps asking what is playing.

    Interruptible, so a change notification does not have to wait out the
    turn it arrived in — which is the difference between lyrics appearing
    the instant a track changes and up to five seconds later.
    """

    def __init__(self):
        self.snapshot = None
        self.artwork_stale = False
        self.artwork_tries = 0
        self.poke = threading.Event()
        self._stop = threading.Event()

    def start(self):
        threading.Thread(target=self._loop, daemon=True,
                         name="playback-poll").start()

    def stop(self):
        self._stop.set()
        self.poke.set()

    def wake(self):
        self.poke.set()

    def believe(self, state):
        """Take a pushed state at face value, carrying artwork forward.

        A broadcast has no artwork URL. Carrying the one we already have
        while the track is the same, and letting the poll fetch a new one,
        is what keeps the colours from dropping to the default palette for
        a second every time somebody hits pause.
        """
        if state is None:
            return
        previous = self.snapshot[0] if self.snapshot else None
        if previous and previous.get("name") == state["name"]:
            state["artwork"] = previous.get("artwork") or ""
        self.snapshot = (state, time.monotonic())
        if not state["artwork"]:
            self.artwork_stale = True
            self.artwork_tries = 0

    def _loop(self):
        while not self._stop.is_set():
            self._once()

    @safety.guard("재생 상태 조회")
    def _once(self):
        """One turn of the poll.

        An exception here used to end the thread outright, and from then on
        nothing noticed a new song — the overlay just kept showing the last
        one. Guarded, a bad turn costs one poll.
        """
        state = player.get_player_state()
        if state is not None:
            self.snapshot = (state, time.monotonic())
            self.artwork_stale = False
            self.artwork_tries = 0
        elif self.snapshot and self.snapshot[0] is not None:
            # The player quit or stopped; the notification for that may not
            # arrive, so the poll is what notices.
            self.snapshot = (None, 0.0)

        hurry = self.artwork_stale and self.artwork_tries < ARTWORK_RETRIES
        if hurry:
            self.artwork_tries += 1
        self.poke.wait(0.4 if hurry else POLL_INTERVAL)
        self.poke.clear()
