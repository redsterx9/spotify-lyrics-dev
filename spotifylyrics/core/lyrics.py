"""Time-synced lyric lookup: lrclib, NetEase, credits and tempo.

Split out of the old `sources` module, which held this together with the
code that asks the Mac what Spotify is playing. Everything here is plain
Python and HTTP — the same lyrics, matched the same way, on either system —
so it moved into `core` unchanged. Reading playback state is the half that
could not come along; it lives behind `core.player` now.

This file used to do three jobs at once: ask the sources, decide whether
their answers were the right song, and assemble what the overlay draws.
The deciding moved to `core.lyricmatch` and the asking to `core.lyricnet`,
because the middle one turned out to be the whole problem.

The short version of what changed, with the long version in
`lyricmatch`'s docstring: a source's declared duration is not evidence.
lrclib holds eight copies of 검정치마's Antifreeze with identical lyrics
and declared lengths from 50 to 260 seconds for a five-minute song, and
the old ±10s gate threw away all eight. Meanwhile the fallback that
matched on a bare title and a three-second duration coincidence — with no
check on the artist at all — is what put somebody else's words on screen,
since lrclib has seventeen different songs called 청춘. Korean indie hits
both of those at once, so the catalogue came out roughly half empty and
part of the remainder was wrong.

Now: every way of asking goes out at once rather than one at a time,
everything that comes back is pooled, and `lyricmatch` ranks the pool on
the title, the artist, the album, and the lyric file's own last timestamp
— the only length in any of this that came from somebody who timed the
words. The answer is written to a cache keyed on the song, so the second
play of a track costs nothing.
"""

import re

from . import lyricnet, safety
from .lyricmatch import (                      # noqa: F401  re-exported
    ARTIST_MIN,
    TITLE_MIN,
    Candidate,
    album_score,
    artist_score,
    artist_variants,
    choose,
    judge,
    name_key,
    search_title,
    title_key,
    title_score,
)

LRCLIB_BASE = "https://lrclib.net/api"
NETEASE_BASE = "https://music.163.com/api"

# How many spellings of the credit are worth *asking* about. The old code
# ran the whole cascade once per spelling, which is where a collaboration
# spent fifteen requests. Spellings are a matching problem, not a querying
# one: every variant of each side is compared locally, for free, so the
# queries only need the two that are most likely to be indexed.
QUERY_ARTISTS = 2
# When one answer is good enough to stop waiting for the others: the act
# is recognised, and the title, the album and the clock all agree too. Set
# where it is because the point of the fan-out is to see the whole field
# before choosing — settling early is only safe when the row in hand is
# about as good as a row can be, and a song that scores below this is
# exactly the kind that used to get matched wrong.
SETTLE_CONFIDENCE = 0.93
# How many of NetEase's results are worth downloading. Its search answers
# with metadata only, so each one costs a round trip — and the closest
# match is often a remaster with no lyrics attached, so it is worth having
# a second and third to fall through to.
NETEASE_FETCH = 3
NETEASE_HEADERS = {
    "User-Agent": "Mozilla/5.0",
    "Referer": "https://music.163.com/",
}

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


class Want:
    """The track we are looking for, as the matcher wants to read it."""

    __slots__ = ("artist", "title", "album", "duration")

    def __init__(self, artist, title, album, duration):
        self.artist = artist or ""
        self.title = title or ""
        self.album = album or ""
        self.duration = float(duration or 0.0)

    def __repr__(self):                         # pragma: no cover
        return (f"<Want {self.artist!r} — {self.title!r} "
                f"[{self.album!r}] {self.duration:.0f}s>")


def parse_lrc(synced_text):
    lines = []
    tag_re = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]")
    for raw_line in (synced_text or "").split("\n"):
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


# --------------------------------------------------------------------------
# lrclib
# --------------------------------------------------------------------------

def _lrclib_jobs(want, broad):
    """Ways of asking lrclib for this song, as callables to run at once.

    Asked in two waves. The first wave is the questions that name both the
    song and the act, which is nearly always enough; the second is the
    wide net, and most songs never pay for it.

    **Wave one.** The exact `/get` lands cleanly when all four fields
    agree, which for a Western release they usually do. The title *as
    Spotify wrote it* finds 실리카겔's "Tik Tak Tok", because that is how
    it is filed. The title *stripped* finds Kangziwon's "Catchball",
    because Spotify calls that track "Catchball - guitar version" and
    lrclib does not do the stripping for us — asked raw, the search
    returns nothing at all. That one query accounts for every remaster,
    live take, instrumental and alternate version in a library.

    **Wave two.** The second spelling of the credit, for a collaboration
    filed under whichever name the uploader typed. The free-text `q`, for
    records whose title and artist sit in fields we did not guess. And the
    bare title, asked with no artist at all on purpose: lrclib filters
    server-side on the name we send, and no server-side filter can know
    that SE SO NEON and 새소년 are one band — but `lyricmatch` can, once
    it has the row in hand.

    That last one used to be where the wrong lyrics came from, and the
    danger moved rather than the query: the matcher now refuses an
    unverified title match unless the title is exact, the clock agrees,
    the file covers the song, and no other act in the pool has a song by
    that name.
    """
    stripped = search_title(want.title) or want.title
    names = artist_variants(want.artist)[:QUERY_ARTISTS]
    lead = names[0] if names else want.artist
    second = names[1] if len(names) > 1 else None

    def search(params):
        return lambda: lyricnet.get_json(f"{LRCLIB_BASE}/search", params=params)

    if broad:
        jobs = []
        if second:
            jobs.append(search({"track_name": stripped, "artist_name": second}))
        jobs.append(search({"q": f"{stripped} {lead}".strip()}))
        jobs.append(search({"q": stripped}))
        return jobs

    def get_exact():
        return lyricnet.get_json(f"{LRCLIB_BASE}/get", params={
            "artist_name": want.artist,
            "track_name": want.title,
            "album_name": want.album,
            "duration": round(want.duration),
        })

    jobs = [
        get_exact,
        search({"track_name": want.title, "artist_name": lead}),
    ]
    if title_key(stripped) != title_key(want.title):
        jobs.append(search({"track_name": stripped, "artist_name": lead}))
    return jobs


def _lrclib_candidates(payloads):
    """Everything lrclib had to say, pooled and de-duplicated.

    lrclib returns the lyrics inline with the search results, so these
    arrive fully loaded — there is no second round trip to rank for, and
    the matcher can weigh the words themselves rather than a promise about
    them. It is also why the five queries above are affordable: they each
    bring back the answer, not a pointer to it.
    """
    out, seen = [], set()
    for payload in payloads:
        if payload is None:
            continue
        rows = payload if isinstance(payload, list) else [payload]
        for row in rows:
            if not isinstance(row, dict):
                continue
            ident = row.get("id")
            if ident is not None:
                if ident in seen:
                    continue
                seen.add(ident)
            lines = parse_lrc(row.get("syncedLyrics") or "")
            out.append(Candidate(
                source="lrclib",
                ident=ident,
                title=row.get("trackName") or row.get("name") or "",
                artist=row.get("artistName") or "",
                album=row.get("albumName") or "",
                duration=row.get("duration") or 0,
                synced=bool(lines),
                lines=lines,
                has_plain=bool(row.get("plainLyrics")),
            ))
    return out


# --------------------------------------------------------------------------
# NetEase
# --------------------------------------------------------------------------

def _netease_jobs(want, broad=False):
    """Two searches: the song with its artist, and the song alone.

    NetEase writes artists in Chinese — 검정치마 is filed as 黑裙子, 백예린
    as 白艺潾 — so the name in the query is a hint rather than a filter, and
    the title-only search is often the one that lands. They ride along with
    the lrclib waves, in the same breath, because by the time we know
    whether lrclib answered it is too late to start a round trip for free.
    """
    stripped = search_title(want.title) or want.title
    names = artist_variants(want.artist)[:1]
    lead = names[0] if names else want.artist

    def search(query):
        return lambda: lyricnet.get_json(
            f"{NETEASE_BASE}/search/get",
            params={"s": query, "type": 1, "limit": 10},
            headers=NETEASE_HEADERS,
        )

    if broad:
        return [search(stripped)]
    return [search(f"{stripped} {lead}".strip())]


def _netease_candidates(want, payloads):
    """NetEase's search results as candidates, with no lyrics yet."""
    out, seen = [], set()
    for payload in payloads:
        if not isinstance(payload, dict):
            continue
        songs = (payload.get("result") or {}).get("songs") or []
        for song in songs:
            ident = song.get("id")
            if ident is None or ident in seen:
                continue
            seen.add(ident)
            credited = [a.get("name", "") for a in (song.get("artists") or [])]
            out.append(Candidate(
                source="netease",
                ident=ident,
                title=song.get("name") or "",
                artist=" / ".join(n for n in credited if n),
                album=((song.get("album") or {}).get("name") or ""),
                duration=(song.get("duration") or 0) / 1000.0,
                synced=True,          # assumed until the fetch says otherwise
                payload=credited,
            ))
    return out


def _netease_load(want, candidates):
    """Download the lyrics for the most promising of these, in parallel.

    NetEase's closest match is often a remaster or a karaoke cut with no
    lyrics attached, which is why more than one is fetched: the matcher
    gets to choose between what actually arrived rather than between
    promises.
    """
    ranked = []
    for candidate in candidates:
        verdict = judge(want, candidate)
        if verdict is not None:
            ranked.append((verdict.tier, -verdict.confidence, candidate))
    if not ranked:
        return []
    ranked.sort(key=lambda row: row[:2])
    picked = [row[2] for row in ranked[:NETEASE_FETCH]]

    def fetch(candidate):
        return lambda: lyricnet.get_json(
            f"{NETEASE_BASE}/song/lyric",
            params={"id": candidate.ident, "lv": 1, "kv": 1, "tv": -1},
            headers=NETEASE_HEADERS,
        )

    out = []
    for candidate, payload in zip(picked,
                                  lyricnet.gather(fetch(c) for c in picked)):
        if not isinstance(payload, dict):
            continue
        lines = parse_lrc((payload.get("lrc") or {}).get("lyric") or "")
        if not lines:
            candidate.synced = False
            continue
        # NetEase writes every name in Chinese — 백예린 is filed as 白艺潾 —
        # and those names end up in the credits. It also tells us what it
        # calls this song's artist, so the ones that match can be put back
        # into the name the listener knows.
        candidate.lines = _restore_artist_name(
            lines, candidate.payload or [], want.artist)
        # NetEase carries a human translation of its own for a lot of East
        # Asian songs. Where it is the language the listener asked for, it
        # is worth far more than anything we can machine out.
        candidate.translated = parse_lrc(
            (payload.get("tlyric") or {}).get("lyric") or "")
        out.append(candidate)
    return out


def _restore_artist_name(lines, credited_as, artist):
    """Swap NetEase's Chinese spelling of the artist for their own name.

    Only for names NetEase itself lists as this song's artist — that is the
    one case where we know the two spellings are the same person, so a
    guest writer with a genuinely Chinese name is left alone.

    Anything we already recognise is left alone too. Without that a
    collaboration had its credits rewritten from "혁오" to the whole
    "HYUKOH, Sunset Rollercoaster" string Spotify happened to hand us.
    """
    known = {name_key(v) for v in artist_variants(artist)}
    aliases = [name for name in credited_as
               if name and name_key(name) not in known]
    if not aliases or not artist:
        return lines
    out = []
    for stamp, text in lines:
        for alias in aliases:
            if alias in text:
                text = text.replace(alias, artist)
        out.append((stamp, text))
    return out


# --------------------------------------------------------------------------
# The lookup
# --------------------------------------------------------------------------

def _netease_credits(want, candidates=None):
    """Credit lines borrowed from NetEase, for a song lrclib timed.

    lrclib carries the timings and almost never the credits; NetEase
    carries the credits and stamps them all at 00:00. So when the roll is
    switched on and the winning file has no credits in it, the roll is
    filled from the other source rather than from the track name alone.

    Only reached when the listener has the credit roll on. It is the one
    request in here that buys nothing the overlay needs to sing, so it is
    not made on the off chance — and when the lookup settled on wave one
    there may be no NetEase search to reuse, in which case this runs its
    own.
    """
    if not candidates:
        candidates = _netease_candidates(
            want, lyricnet.gather(_netease_jobs(want)))
    for candidate in _netease_load(want, candidates):
        found = [text for _, text in candidate.lines if is_credit_line(text)]
        if found:
            return found
    return []


def resolve(artist, title, album, duration, want_credits=False,
            use_cache=True):
    """Find this song's words. Returns the stored entry for the track.

    The whole network side of the lookup, and nothing that depends on how
    the listener has the overlay set up — which is what makes it
    cacheable. Switching reading language or turning the credit roll on
    re-renders from the same stored answer instead of asking the internet
    again.

    The entry has `lines`, `translated`, `plain_only`, `credits`,
    `credits_checked` and `matched`; `matched` is what the answer came
    from and how confident the match was, which is what the log line and
    the doctor report.
    """
    want = Want(artist, title, album, duration)
    key = lyricnet.cache_key(artist, title, album, duration)

    if use_cache:
        entry = lyricnet.recall(key)
        if entry is not None:
            if not (want_credits and not entry.get("credits_checked")
                    and entry.get("lines")):
                return entry
            # Cached while the roll was switched off. The words are good;
            # go back for the credits alone and write them in beside them.
            found = _netease_credits(want)
            return lyricnet.remember(
                key, lyricnet.entry_lines(entry),
                lyricnet.entry_lines(entry, "translated"),
                plain_only=False, matched=entry.get("matched") or {},
                credits=found, credits_checked=True,
            )

    # Two waves, each asked all at once and each read as it arrives. Most
    # songs are settled by the first thing that comes back from wave one
    # and never reach wave two — and because the answers are read in the
    # order they *land* rather than the order they were asked, a clean
    # match is on screen in one round trip instead of after the slowest
    # of six.
    rows, netease_rows = [], []
    best, plain_only = None, False

    for broad in (False, True):
        lrclib_jobs = _lrclib_jobs(want, broad)
        netease_jobs = _netease_jobs(want, broad)
        split = len(lrclib_jobs)
        settled = False

        for index, payload in lyricnet.race(lrclib_jobs + netease_jobs):
            if index >= split:
                netease_rows.append(payload)
                continue
            rows.append(payload)
            # Good enough to stop asking: the act is recognised and the
            # title, album and clock all agree. Anything less certain
            # waits for the rest of the field, because the alternative is
            # taking the first row that cleared a bar — which is the
            # mistake this whole rewrite is here to undo.
            verdict, _ = choose(want, _lrclib_candidates([payload]),
                                allow_unverified=False)
            if verdict is not None and verdict.tier == 1 \
                    and verdict.confidence >= SETTLE_CONFIDENCE:
                best, settled = verdict, True
                break

        if settled:
            break

        pool = _lrclib_candidates(rows)
        best, found_plain = choose(want, pool)
        # Accumulated rather than assigned: wave two re-judges wave one's
        # rows too, but it must not forget that wave one already turned up
        # an un-timed copy. "No time-synced lyrics" and "no lyrics" are
        # different things to tell the listener.
        plain_only = plain_only or found_plain
        if best is not None:
            break

        # lrclib is the better source for this — community-timed, and it
        # spells Korean names the way Korea does — so NetEase's downloads
        # are only paid for once lrclib has come back with nothing we
        # believe. Its searches have already run, alongside lrclib's, so
        # what is left to pay for is the words themselves.
        netease_pool = _netease_candidates(want, netease_rows)
        if netease_pool:
            loaded = _netease_load(want, netease_pool)
            found, netease_plain = choose(want, loaded)
            plain_only = plain_only or netease_plain
            if found is not None:
                best = found
                break

    netease_pool = _netease_candidates(want, netease_rows)

    if best is None:
        return lyricnet.remember(key, [], plain_only=bool(plain_only),
                                 credits=[], credits_checked=True)

    candidate = best.candidate
    matched = {
        "source": candidate.source,
        "id": candidate.ident,
        "artist": candidate.artist,
        "title": candidate.title,
        "album": candidate.album,
        "duration": candidate.duration,
        "tier": best.tier,
        "confidence": round(best.confidence, 3),
    }
    safety.log(
        f"lyrics: {artist} — {title} -> {candidate.source} "
        f"tier{best.tier} conf={best.confidence:.2f} "
        f"[{candidate.artist} — {candidate.title}]"
    )

    credits = [text for _, text in candidate.lines if is_credit_line(text)]
    checked = bool(credits) or not want_credits
    if want_credits and not credits and candidate.source != "netease":
        credits = _netease_credits(want, netease_pool)
        checked = True

    return lyricnet.remember(
        key, candidate.lines, candidate.translated, plain_only=False,
        matched=matched, credits=credits, credits_checked=checked,
    )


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
    entry = resolve(artist, title, album, duration, want_credits=show_credits)
    lines = lyricnet.entry_lines(entry)
    if not lines:
        return [], bool(entry.get("plain_only")), 0, []

    meta = {"artist": artist, "title": title, "album": album}
    body, credits, alternates = _post_process(
        lines, show_credits, duration, meta, credit_lang,
        entry.get("credits") or (),
    )
    alternates = _merge_translation(
        body, alternates, lyricnet.entry_lines(entry, "translated"))
    return body + credits, False, len(body), alternates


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


def _merge_translation(body, alternates, translated):
    """Line up a separate translation track with the lyrics by timestamp."""
    if not translated:
        return alternates
    by_time = {round(t, 2): text for t, text in translated if text.strip()}
    merged = list(alternates)
    for i, (stamp, _) in enumerate(body):
        if i >= len(merged):
            break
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


def fetch_netease(artist, title, duration, with_translation=False):
    """NetEase on its own, for the handful of callers that ask for it by name.

    The main lookup reaches NetEase through `resolve`, which runs its
    searches alongside lrclib's. This is the standalone door, kept because
    the settings window's doctor and the Mac app's older call sites use it.
    """
    want = Want(artist, title, "", duration)
    candidates = _netease_candidates(want, lyricnet.gather(_netease_jobs(want)))
    loaded = _netease_load(want, candidates)
    best, _plain = choose(want, loaded)
    if best is None:
        return ([], []) if with_translation else []
    lines = best.candidate.lines
    return (lines, best.candidate.translated) if with_translation else lines


def forget(artist=None, title=None, album=None, duration=None):
    """Throw away what we decided for a song, so the next play asks again.

    The honest answer to "these are the wrong lyrics". Without an argument,
    forgets everything.
    """
    lyricnet.forget(artist, title, album, duration)


def fetch_bpm(artist, title, duration):
    """Tempo for a track, or None.

    Spotify's scripting interface exposes no tempo, so this goes through
    MusicBrainz for an id and AcousticBrainz for the analysis. Recordings
    are matched on length — the same title often covers live takes and
    remasters at quite different tempos.
    """
    query = f'artist:"{artist}" AND recording:"{title}"'
    payload = lyricnet.get_json(
        f"{MUSICBRAINZ_BASE}/recording/",
        params={"query": query, "fmt": "json", "limit": 8},
        headers=MUSICBRAINZ_HEADERS,
    )
    if not isinstance(payload, dict):
        return None
    recordings = payload.get("recordings") or []

    target_ms = duration * 1000
    ranked = sorted(
        (abs((rec.get("length") or 0) - target_ms), rec.get("id"))
        for rec in recordings if rec.get("id")
    )
    tries = [mbid for delta, mbid in ranked[:BPM_MAX_TRIES]
             if delta <= BPM_DURATION_TOLERANCE_MS]
    if not tries:
        return None

    def analysis(mbid):
        return lambda: lyricnet.get_json(
            f"{ACOUSTICBRAINZ_BASE}/{mbid}/low-level")

    for found in lyricnet.gather(analysis(mbid) for mbid in tries):
        if not isinstance(found, dict):
            continue
        bpm = (found.get("rhythm") or {}).get("bpm")
        if bpm and BPM_MIN <= bpm <= BPM_MAX:
            return float(bpm)
    return None
