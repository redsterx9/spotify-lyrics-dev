"""Spotify playback state and time-synced lyric lookup."""

import difflib
import re
import subprocess
import time
import unicodedata

import requests

from . import safety

LRCLIB_BASE = "https://lrclib.net/api"
NETEASE_BASE = "https://music.163.com/api"
NETEASE_DURATION_TOLERANCE_MS = 5000
NETEASE_MAX_TRIES = 4
# Neither source is asked for a song; both are asked a question and hand
# back a list. Ranking that list by length alone is how "Little Balcony"
# came back with the words to "위잉위잉": a search for one 혁오 song returns
# every 혁오 song, and whichever happened to run for about the same time
# won. A song's title is the one thing both sources spell the way Spotify
# does — NetEase translates the *artist* (검정치마 is filed as 黑裙子) but
# leaves 째깍째깍, Antifreeze and 좋은 날 exactly as they are — so the title
# is what a match has to be judged on. Below this, no lyrics at all: an
# empty overlay is a smaller lie than the wrong song's words.
TITLE_MIN = 0.62
LRCLIB_DURATION_TOLERANCE = 10.0        # seconds, for search results only
# A second pass, asked with the title alone. Spotify and NetEase do not
# always agree on who made a record — a split single, a collaboration
# album, a label reissue — and the artist-qualified search then finds
# nothing at all. Searching the bare title finds it, so this pass exists;
# it is held to an exact name and a tight length because without the
# artist that is all there is to go on.
TITLE_ONLY_MIN = 0.9
TITLE_ONLY_TOLERANCE_MS = 3000
# Nobody writes "who made this" the same way twice. Spotify hands over one
# string; the same record is filed at lrclib under any of
#
#     HYUKOH · Hyukoh · hyukoh · HYUKOH; Sunset Rollercoaster
#     HYUKOH,Sunset Rollercoaster · 落日飛車 Sunset Rollercoaster
#
# so a collaboration matched nothing at all and the track fell through to
# whatever a bare title search turned up. Each spelling is broken into the
# names it contains and every one of them is tried.
ARTIST_MIN = 0.72
# A separator between two names. Not a space: "Daft Punk" is one artist.
ARTIST_SPLIT = re.compile(
    r"\s*(?:[,;&/／・、×✕+]|\bfeat\.?\b|\bfeaturing\b|\bwith\b|\bvs\.?\b)\s*",
    re.IGNORECASE,
)
# …except where the script changes across one. Spotify files this act as
# "落日飛車 Sunset Rollercoaster" — one artist under two writing systems,
# and the sources index them separately.
SCRIPT_SEAM = re.compile(
    r"(?<=[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7a3])\s+(?=[A-Za-z])"
    r"|(?<=[A-Za-z])\s+(?=[\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7a3])"
)

# Credits roll after the song's last sung line.
CREDIT_LEAD_IN = 4.0
CREDIT_GAP = 3.0
CREDIT_MIN_GAP = 1.2
# Two lyric lines this close together are one line and its translation, not
# two things to sing.
SAME_LINE_EPSILON = 0.05
# A blank entry only clears the display if it opens a gap this long.
BLANK_MIN_GAP = 8.0

MUSICBRAINZ_BASE = "https://musicbrainz.org/ws/2"
ACOUSTICBRAINZ_BASE = "https://acousticbrainz.org/api/v1"
MUSICBRAINZ_HEADERS = {"User-Agent": "SpotifyLyricsOverlay/1.0 (personal use)"}
BPM_DURATION_TOLERANCE_MS = 6000
BPM_MAX_TRIES = 5
BPM_MIN, BPM_MAX = 40, 220

NETEASE_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://music.163.com/",
}

CREDIT_RE = re.compile(
    r"^\s*(作词|作曲|编曲|編曲|制作人|製作人|原唱|混音|母带|母帶|吉他|贝斯|貝斯|鼓|"
    r"和声|和聲|录音|錄音|监制|監製|出品|发行|發行|词|詞|曲|OP|SP)\s*[:：]",
    re.IGNORECASE,
)

# Credit roles arrive in Chinese from NetEase; the names beside them are kept
# as written, since transliterating a person's name only garbles it.
CREDIT_ROLES = {
    "ko": {
        "作词": "작사", "作詞": "작사", "词": "작사", "詞": "작사",
        "作曲": "작곡", "曲": "작곡",
        "编曲": "편곡", "編曲": "편곡",
        "制作人": "프로듀서", "製作人": "프로듀서",
        "原唱": "원곡", "混音": "믹싱",
        "母带": "마스터링", "母帶": "마스터링",
        "吉他": "기타", "贝斯": "베이스", "貝斯": "베이스", "鼓": "드럼",
        "和声": "코러스", "和聲": "코러스",
        "录音": "녹음", "錄音": "녹음",
        "监制": "감수", "監製": "감수",
        "出品": "제작", "发行": "배급", "發行": "배급",
        "OP": "출판", "SP": "배급사",
    },
    "en": {
        "作词": "Lyrics", "作詞": "Lyrics", "词": "Lyrics", "詞": "Lyrics",
        "作曲": "Music", "曲": "Music",
        "编曲": "Arrangement", "編曲": "Arrangement",
        "制作人": "Producer", "製作人": "Producer",
        "原唱": "Originally by", "混音": "Mixing",
        "母带": "Mastering", "母帶": "Mastering",
        "吉他": "Guitar", "贝斯": "Bass", "貝斯": "Bass", "鼓": "Drums",
        "和声": "Backing vocals", "和聲": "Backing vocals",
        "录音": "Recording", "錄音": "Recording",
        "监制": "Supervision", "監製": "Supervision",
        "出品": "Presented by", "发行": "Distribution", "發行": "Distribution",
        "OP": "Publisher", "SP": "Sub-publisher",
    },
}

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


def can_control_player():
    """Whether the app we are reading will answer us."""
    return (can_control_music() if active_player() == "music"
            else can_control_spotify())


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


def player_choice():
    """Which app the listener wants read: "spotify", "music", or None."""
    from .config import config
    want = config.get("player")
    if want in ("spotify", "music"):
        return want
    return None


def active_player():
    """Which app to read now.

    On auto, whichever is playing wins, and Spotify breaks the tie — it is
    the one this app was built around and the only one that can hand over
    an artwork URL.
    """
    want = player_choice()
    if want:
        return want
    for name, running in (("spotify", spotify_running()),
                          ("music", music_running())):
        if running:
            state = _read_player(name)
            if state is not None and state["playing"]:
                return name
    if spotify_running():
        return "spotify"
    return "music" if music_running() else "spotify"


def player_running(name=None):
    name = name or active_player()
    return music_running() if name == "music" else spotify_running()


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


def _read_player(name):
    return get_music_state() if name == "music" else get_spotify_state()


# What is playing, so the settings window can say whose timing the sync
# dial is about to move. Held here rather than passed around: the window
# and the controller never meet.
_now_playing = None


def set_now_playing(track):
    global _now_playing
    _now_playing = track


def now_playing():
    return _now_playing


def last_state_error():
    """The reason state could not be read, for the doctor to report."""
    return _last_state_error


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


def parse_lrc(synced_text):
    lines = []
    tag_re = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
    for raw_line in synced_text.split("\n"):
        tags = tag_re.findall(raw_line)
        if not tags:
            continue
        text = tag_re.sub("", raw_line).strip()
        for minutes, seconds in tags:
            lines.append((int(minutes) * 60 + float(seconds), text))
    lines.sort(key=lambda item: item[0])
    return lines


def is_credit_line(text):
    return bool(CREDIT_RE.match(text))


def _title_key(text):
    """A title reduced to what two spellings of the same song agree on.

    Bracketed tails go — "(Remix)", "[Live]", "(feat. …)" — along with a
    trailing " - Remastered 2011" and every separator, so that the same
    song written two ways lands on the same string.
    """
    text = unicodedata.normalize("NFKC", text or "").casefold()
    text = re.sub(r"[\(\[（【].*?[\)\]）】]", " ", text)
    text = re.sub(r"\s[-–—]\s.*$", " ", text)
    text = re.sub(r"\bfeat\.?\b.*$", " ", text)
    text = re.sub(r"\bwith\b.*$", " ", text)
    return re.sub(r"[^0-9a-z\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7a3]+", "", text)


def artist_variants(artist):
    """Every spelling of the credit worth asking a source about.

    The whole string first — it is the most specific thing we know — then
    each name inside it. Order matters: a search for the full credit that
    happens to land is a better answer than one for the lead alone.
    """
    artist = (artist or "").strip()
    if not artist:
        return []
    out = [artist]
    parts = [p.strip() for p in ARTIST_SPLIT.split(artist) if p.strip()]
    if len(parts) == 1:
        parts = [p.strip() for p in SCRIPT_SEAM.split(artist) if p.strip()]
    for part in parts:
        if part not in out:
            out.append(part)
    return out


# Chinese is written two ways and the sources do not agree on which.
# Spotify hands over 我是一隻魚 and 落日飛車; NetEase files 我是一只鱼 and
# 落日飞车. Character by character those are 60% and 50% alike — just under
# the bar — so a track that used to have lyrics stopped having them. What
# the two spellings do share is the reading, and pypinyin is already here
# for the pronunciation guide.
#
# Kana rules a string out: Japanese kanji would be read as Chinese and
# could bridge two titles that have nothing to do with each other.
_HAN = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")
_KANA = re.compile(r"[\u3040-\u30ff]")
_pinyin = None


def _reading_key(text):
    """How a Chinese string is said, or None when it is not Chinese."""
    global _pinyin
    if not text or _KANA.search(text) or not _HAN.search(text):
        return None
    if _pinyin is None:
        try:
            from pypinyin import lazy_pinyin
            _pinyin = lazy_pinyin
        except ImportError:                     # pragma: no cover
            _pinyin = False
    if not _pinyin:
        return None
    try:
        return re.sub(r"[^0-9a-z]+", "", "".join(_pinyin(text)).casefold())
    except Exception:
        return None


def _reading_match(a, b, direct):
    """`direct`, raised to what the two readings say if they agree.

    `a` is always the side Spotify gave us, and it is checked first on
    purpose: pypinyin's tables cost 56MB and 63ms to load, and a search for
    a Korean song routinely turns up Chinese-titled results. Reading `a`
    first means only somebody actually playing Chinese music ever pays for
    the dictionary.
    """
    ra = _reading_key(a)
    if not ra:
        return direct
    rb = _reading_key(b)
    if not rb:
        return direct
    if ra == rb:
        return 1.0
    if ra in rb or rb in ra:
        return max(direct, 0.9)
    return max(direct, difflib.SequenceMatcher(None, ra, rb).ratio())


def _name_key(text):
    return re.sub(r"[^0-9a-z\u3040-\u30ff\u4e00-\u9fff\uac00-\ud7a3]+", "",
                  unicodedata.normalize("NFKC", text or "").casefold())


def artist_score(wanted, found):
    """0..1 — how likely these two credits are the same act.

    Compared name by name, so "HYUKOH" answers for
    "HYUKOH; Sunset Rollercoaster" and the other way round. A shared name
    is enough: a split single is still the record we asked for.
    """
    ours = {_name_key(v) for v in artist_variants(wanted)} - {""}
    theirs = {_name_key(v) for v in artist_variants(found)} - {""}
    if not ours or not theirs:
        return 0.0
    if ours & theirs:
        return 1.0
    best = 0.0
    for a in ours:
        for b in theirs:
            if a in b or b in a:
                pair = 0.85
            else:
                pair = difflib.SequenceMatcher(None, a, b).ratio()
            best = max(best, _reading_match(a, b, pair))
    return best


def title_score(wanted, found):
    """0..1 — how likely these two names are the same song."""
    a, b = _title_key(wanted), _title_key(found)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    # One inside the other covers "좋은 날" against "좋은 날 (Inst.)" and the
    # handful of releases that append a subtitle we did not strip.
    if a in b or b in a:
        return _reading_match(a, b, 0.9)
    return _reading_match(a, b, difflib.SequenceMatcher(None, a, b).ratio())


def fetch_lyrics(artist, title, album, duration, show_credits=False,
                 credit_lang="ko"):
    """Return (lines, plain_only, credit_from, alternates).

    `credit_from` is the index where the credits begin — they are always the
    tail, since they get re-timed to roll after the last lyric. The overlay
    draws them differently, so it has to be able to tell them apart, and by
    then the role names have been localised past what CREDIT_RE matches.

    `alternates` is one entry per body line: the text a bilingual file
    stamped at the same moment, or "" when there was none.

    `lines` only ever comes from real LRC timestamps. A song with no synced
    lyrics reports plain_only=True and no lines — inventing timestamps from
    the duration makes the overlay drift out of sync with the song.
    """
    meta = {"artist": artist, "title": title, "album": album}

    lines, plain_only = _fetch_lrclib(artist, title, album, duration)
    if lines:
        # lrclib carries the timings but almost never the credits, so borrow
        # those from NetEase rather than falling back to the track name.
        extra = []
        if show_credits and not any(is_credit_line(t) for _, t in lines):
            extra = [
                t for _, t in fetch_netease(artist, title, duration)
                if is_credit_line(t)
            ]
        body, credits, alternates = _post_process(
            lines, show_credits, duration, meta, credit_lang, extra
        )
        return body + credits, False, len(body), alternates

    netease, translated = fetch_netease(
        artist, title, duration, with_translation=True
    )
    if netease:
        body, credits, alternates = _post_process(
            netease, show_credits, duration, meta, credit_lang
        )
        alternates = _merge_translation(body, alternates, translated)
        return body + credits, False, len(body), alternates

    return [], plain_only, 0, []


def _post_process(lines, show_credits, duration, meta=None, credit_lang="ko",
                  extra_credits=()):
    """Split into (body, credits), with the credits re-timed to the end.

    Sources stamp credits at 00:00, so left alone they play as the opening
    lines of the song instead of closing it out.
    """
    body, alternates = _split_bilingual(_drop_short_blanks(
        [(t, text) for t, text in lines if not is_credit_line(text)]
    ))
    if not show_credits:
        return body, [], alternates

    found = [text for _, text in lines if is_credit_line(text)] or list(extra_credits)
    # Close on the track itself either way, so the roll never ends on a
    # source that simply had nothing to say.
    credits = [_localize_credit(text, credit_lang) for text in found]
    credits += _track_credits(meta)
    if not credits:
        return body, [], alternates

    start = (body[-1][0] + CREDIT_LEAD_IN) if body else CREDIT_LEAD_IN
    gap = CREDIT_GAP
    room = duration - start
    if room > 0 and len(credits) * gap > room:
        gap = max(room / len(credits), CREDIT_MIN_GAP)

    return (body,
            [(start + i * gap, text) for i, text in enumerate(credits)],
            alternates)


def _accepted(songs, title, duration, floor, tolerance_ms):
    """Whether any of these is plausibly the song we asked for."""
    target_ms = duration * 1000
    return any(
        abs(song.get("duration", 0) - target_ms) <= tolerance_ms
        and title_score(title, song.get("name", "")) >= floor
        for song in songs
    )


def _restore_artist_name(lines, credited_as, artist):
    """Swap NetEase's Chinese spelling of the artist for their own name.

    Only for names NetEase itself lists as this song's artist — that is the
    one case where we know the two spellings are the same person, so a
    guest writer with a genuinely Chinese name is left alone.
    """
    # Anything we already recognise is left alone. Without this a
    # collaboration had its credits rewritten from "혁오" to the whole
    # "HYUKOH, Sunset Rollercoaster" string Spotify happened to hand us.
    known = {_name_key(v) for v in artist_variants(artist)}
    aliases = [name for name in credited_as
               if name and _name_key(name) not in known]
    if not aliases or not artist:
        return lines
    out = []
    for stamp, text in lines:
        for alias in aliases:
            if alias in text:
                text = text.replace(alias, artist)
        out.append((stamp, text))
    return out


def _merge_translation(body, alternates, translated):
    """Line up a separate translation track with the lyrics by timestamp."""
    if not translated:
        return alternates
    by_time = {round(t, 2): text for t, text in translated if text.strip()}
    merged = list(alternates)
    for i, (stamp, _) in enumerate(body):
        if merged[i]:
            continue
        found = by_time.get(round(stamp, 2))
        if found is None:
            # Sources round differently; accept the nearest within a beat.
            for t, text in translated:
                if abs(t - stamp) < SAME_LINE_EPSILON:
                    found = text
                    break
        if found:
            merged[i] = found
    return merged


def _split_bilingual(lines):
    """Pull a second language back out of a bilingual lyric file.

    Some uploads stamp the original and a translation at the *same* time,
    one after the other. Read as lyrics, that shows a language nobody asked
    for and puts two lines on screen for one line of singing.

    Returns (lines, alternates) where alternates[i] is the extra text that
    shared a timestamp with lines[i] — a ready-made human translation, which
    beats anything a machine will produce for it.
    """
    out, alternates = [], []
    for stamp, text in lines:
        if out and abs(out[-1][0] - stamp) < SAME_LINE_EPSILON and not alternates[-1]:
            alternates[-1] = text
            continue
        out.append((stamp, text))
        alternates.append("")
    return out, alternates


def _localize_credit(text, lang):
    """Render a credit's role in the reading language, keeping the name."""
    match = CREDIT_RE.match(text)
    if not match:
        return text
    roles = CREDIT_ROLES.get(lang) or CREDIT_ROLES["en"]
    label = roles.get(match.group(1)) or roles.get(match.group(1).upper())
    if not label:
        return text
    value = text[match.end():].strip()
    return f"{label} · {value}" if value else label


def _drop_short_blanks(lines):
    """Remove blank markers that would wipe a line mid-phrase.

    LRC files punctuate phrases with empty entries. Honouring one a couple
    of seconds after a lyric blanks the display while it is still being
    sung, so a blank only counts when it opens a real instrumental gap.
    """
    out = []
    for i, (t, text) in enumerate(lines):
        if text.strip():
            out.append((t, text))
            continue
        next_t = lines[i + 1][0] if i + 1 < len(lines) else None
        if next_t is not None and next_t - t >= BLANK_MIN_GAP:
            out.append((t, text))
    return out


def _track_credits(meta):
    if not meta:
        return []
    out = []
    if meta.get("title"):
        out.append(f"♪ {meta['title']}")
    if meta.get("artist"):
        out.append(meta["artist"])
    album = meta.get("album")
    if album and album != meta.get("title"):
        out.append(album)
    return out


def fetch_bpm(artist, title, duration):
    """Tempo for a track, or None.

    Spotify's scripting interface exposes no tempo, so this goes through
    MusicBrainz for an id and AcousticBrainz for the analysis. Recordings
    are matched on length — the same title often covers live takes and
    remasters at quite different tempos.
    """
    try:
        query = f'artist:"{artist}" AND recording:"{title}"'
        r = requests.get(
            f"{MUSICBRAINZ_BASE}/recording/",
            params={"query": query, "fmt": "json", "limit": 8},
            headers=MUSICBRAINZ_HEADERS,
            timeout=8,
        )
        if r.status_code != 200:
            return None
        recordings = r.json().get("recordings") or []
    except Exception:
        return None

    target_ms = duration * 1000
    ranked = sorted(
        (
            (abs((rec.get("length") or 0) - target_ms), rec.get("id"))
            for rec in recordings
            if rec.get("id")
        ),
    )

    for delta, mbid in ranked[:BPM_MAX_TRIES]:
        if delta > BPM_DURATION_TOLERANCE_MS:
            break
        try:
            r = requests.get(
                f"{ACOUSTICBRAINZ_BASE}/{mbid}/low-level", timeout=8
            )
            if r.status_code != 200:
                continue
            bpm = (r.json().get("rhythm") or {}).get("bpm")
        except Exception:
            continue
        if bpm and BPM_MIN <= bpm <= BPM_MAX:
            return float(bpm)

    return None


def _fetch_lrclib(artist, title, album, duration):
    """lrclib, asked once per way of spelling the artist.

    A collaboration is filed under whichever credit the uploader typed, and
    Spotify hands us a different one — so an exact `/get` on the string we
    were given matched nothing at all for those tracks, and the search
    beside it was asked the same unanswerable question.
    """
    payloads = []
    names = artist_variants(artist) or [artist]

    for name in names:
        data = _lrclib_get(name, title, album, duration)
        if data is not None:
            payloads.append(data)
            break

    for name in names:
        found = _lrclib_search(name, title, artist, duration)
        if found:
            payloads.extend(found)
            break
    else:
        # None of the spellings we know matched anything. The remaining
        # case is a name written in another script entirely — Spotify says
        # 혁오, lrclib says HYUKOH, and no amount of string comparison
        # bridges that. Ask for the title alone and let the clock decide:
        # an exact name and a length inside two seconds is a narrow enough
        # opening that the wrong song rarely fits through it, and the
        # alternative for these tracks is no lyrics at all.
        payloads.extend(_lrclib_by_title(title, duration))

    plain_only = False
    for data in payloads:
        synced = data.get("syncedLyrics")
        if synced:
            lines = parse_lrc(synced)
            if lines:
                return lines, False
        if data.get("plainLyrics"):
            plain_only = True
    return [], plain_only


def _lrclib_get(name, title, album, duration):
    """The server matches this one on all four fields, so it needs no vetting."""
    try:
        r = requests.get(
            f"{LRCLIB_BASE}/get",
            params={
                "artist_name": name,
                "track_name": title,
                "album_name": album,
                "duration": round(duration),
            },
            timeout=8,
        )
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def _lrclib_search(name, title, artist, duration):
    """Everything that looked related, cut down to what actually is.

    All three have to agree. Title alone is not enough here: Phum Viphurit
    has a "Little Balcony" too, four seconds from the one on AAA LIVE, and
    a title-and-length match would have handed over the wrong song's words.
    """
    try:
        r = requests.get(
            f"{LRCLIB_BASE}/search",
            params={"track_name": title, "artist_name": name},
            timeout=8,
        )
        if r.status_code != 200:
            return []
        rows = r.json() or []
    except Exception:
        return []

    found = []
    for data in rows:
        score = title_score(title, data.get("trackName", ""))
        if score < TITLE_MIN:
            continue
        credit = artist_score(artist, data.get("artistName", ""))
        if credit < ARTIST_MIN:
            continue
        length = data.get("duration") or 0
        if duration and abs(length - duration) > LRCLIB_DURATION_TOLERANCE:
            continue
        found.append((-score, -credit, abs(length - duration), data))
    return [data for *_, data in sorted(found, key=lambda x: x[:3])]


def _lrclib_by_title(title, duration):
    """Same name, same length, whoever it is filed under."""
    if not duration:
        return []
    try:
        r = requests.get(f"{LRCLIB_BASE}/search", params={"q": title},
                         timeout=8)
        if r.status_code != 200:
            return []
        rows = r.json() or []
    except Exception:
        return []

    found = []
    for data in rows:
        if title_score(title, data.get("trackName", "")) < TITLE_ONLY_MIN:
            continue
        delta = abs((data.get("duration") or 0) - duration)
        if delta > TITLE_ONLY_TOLERANCE_MS / 1000.0:
            continue
        found.append((delta, data))
    return [data for _, data in sorted(found, key=lambda x: x[0])]


def _netease_search(query):
    try:
        r = requests.get(
            f"{NETEASE_BASE}/search/get",
            params={"s": query, "type": 1, "limit": 10},
            headers=NETEASE_HEADERS,
            timeout=8,
        )
        if r.status_code != 200:
            return []
        return (r.json().get("result") or {}).get("songs") or []
    except Exception:
        return []


def fetch_netease(artist, title, duration, with_translation=False):
    """lrclib is thin on non-Western catalogues; NetEase fills many gaps.

    With `with_translation`, returns (lines, translated) — the second being
    NetEase's own translation track, empty when the song has none.
    """
    # Once per spelling of the credit. NetEase writes artists in Chinese —
    # 검정치마 is filed as 黑裙子 — so the name is never checked against the
    # results; it is only used to ask a better question.
    songs = []
    for name in (artist_variants(artist) or [artist]):
        songs = _netease_search(f"{title} {name}")
        if _accepted(songs, title, duration, TITLE_MIN,
                     NETEASE_DURATION_TOLERANCE_MS):
            break
    strict = False
    if not _accepted(songs, title, duration, TITLE_MIN,
                     NETEASE_DURATION_TOLERANCE_MS):
        # Nobody there answers to any of those names. Ask for the title on
        # its own, and then insist on it.
        alone = _netease_search(title)
        if _accepted(alone, title, duration, TITLE_ONLY_MIN,
                     TITLE_ONLY_TOLERANCE_MS):
            songs, strict = alone, True
    if strict:
        floor, tolerance = TITLE_ONLY_MIN, TITLE_ONLY_TOLERANCE_MS
    else:
        floor, tolerance = TITLE_MIN, NETEASE_DURATION_TOLERANCE_MS

    target_ms = duration * 1000
    # Ranked by how well the name matches first, and only then by length.
    # Length alone let a search for one song answer with another of the
    # same duration by the same artist, which is a worse failure than
    # finding nothing: the words are confidently wrong and in time.
    scored = []
    for song in songs:
        delta = abs(song.get("duration", 0) - target_ms)
        if delta > tolerance:
            continue
        score = title_score(title, song.get("name", ""))
        if score < floor:
            continue
        scored.append((-score, delta, song.get("id"),
                       tuple(a.get("name", "") for a in (song.get("artists") or []))))
    candidates = [(delta, song_id, credited)
                  for _, delta, song_id, credited in sorted(scored)]

    # The closest duration is often a remaster with no lyrics attached, so
    # keep walking outward until a release actually has some.
    for _, song_id, credited_as in candidates[:NETEASE_MAX_TRIES]:
        try:
            r = requests.get(
                f"{NETEASE_BASE}/song/lyric",
                params={"id": song_id, "lv": 1, "kv": 1, "tv": -1},
                headers=NETEASE_HEADERS,
                timeout=8,
            )
            if r.status_code != 200:
                continue
            payload = r.json()
            lyric = (payload.get("lrc") or {}).get("lyric")
        except Exception:
            continue

        lines = parse_lrc(lyric) if lyric else []
        if lines:
            # NetEase carries a human translation of its own for a lot of
            # East Asian songs. Where it is the language the listener asked
            # for, it is worth far more than anything we can machine out.
            # NetEase writes every name in Chinese — 백예린 is filed as
            # 白艺潾 — and those names end up in the credits. It also tells
            # us what it calls this song's artist, so the ones that match
            # can be put back into the name the listener knows.
            lines = _restore_artist_name(lines, credited_as, artist)
            translated = parse_lrc(
                (payload.get("tlyric") or {}).get("lyric") or ""
            )
            return (lines, translated) if with_translation else lines

    return ([], []) if with_translation else []
