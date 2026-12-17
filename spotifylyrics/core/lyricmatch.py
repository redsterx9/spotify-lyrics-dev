"""Deciding whether a search result is the song that is actually playing.

This was spread through `core.lyrics` as a handful of thresholds applied
inline, each source gating its own results as they arrived. That worked
until it met the Korean indie catalogue, where it failed in both
directions at once: it threw away correct lyrics and it accepted wrong
ones. Both failures came from trusting the wrong field.

What the old code trusted was **the duration a source declares**. Measure
it and it turns out to be noise. lrclib holds eight uploads of 검정치마's
Antifreeze; all eight carry byte-identical lyrics, thirty lines ending at
3:10, and they declare their length as

    50 · 220 · 238 · 242 · 244 · 244 · 244 · 260

for a song that runs five minutes. The number is whatever the uploader's
player happened to report, and for a catalogue that reaches lrclib through
many different pressings and rips it is wrong more often than right. A
±10s gate on that field rejects every one of those eight, so a song with
perfect synced lyrics showed an empty overlay. 혁오's 위잉위잉 declares
0.0. The same gate, loosened to ±3s, is simultaneously the *only* thing
standing between a bare-title search and the wrong song's words — lrclib
has seventeen different songs called 청춘 — so it could not simply be
widened either.

So nothing here gates on a declared duration. Three things are trusted
instead, in this order:

**The title**, which is the one field every source spells the way Spotify
does. NetEase translates the artist — 검정치마 is filed as 黑裙子 — but
leaves 째깍째깍 and Antifreeze alone.

**The artist**, once the same name written two ways can be recognised as
one act. That is most of what this module does: 넬 and Nell, 새소년 and
SE SO NEON, 브로콜리너마저 and "브로콜리너마저 (Broccoli, you too?)" are
each one band, and no amount of character comparison bridges them.

**The album**, which the old code received from lrclib on every result and
threw away. It is nearly as strong as the artist and it survives the
script problem, because an uploader who files a Korean band under a
romanised name still types the album as it is printed on the sleeve.

And where a lyric file is involved, **its own last timestamp**, which is
the only length signal in any of this that came from somebody who actually
listened to the song. A file whose words run two minutes past the end of
what is playing is the wrong file, whatever it declares.

Below the bar, nothing. An empty overlay is a smaller lie than the wrong
song's words, and the old title-only fallback told that lie confidently
and in perfect time.
"""

import difflib
import re
import unicodedata

# How alike two titles must be before they are worth considering at all.
TITLE_MIN = 0.62
# "The same title", for the one path that has nothing else to go on.
TITLE_EXACT = 0.97
# How alike two credits must be to count as one act.
ARTIST_MIN = 0.72
# Albums are compared with the same normalisation as titles, so
# "201" against "201 (Special Edition)" is already an exact match and this
# only has to absorb punctuation and spacing.
ALBUM_MIN = 0.80
# What a field is worth when one side simply does not have it. Neither
# evidence for nor against — a missing album should not sink a candidate
# that agrees on everything else.
UNKNOWN = 0.5

# A lyric file may legitimately end a little past the track: an uploader
# stamps a trailing blank, or times the album edit of a single. Past this
# it is a different, longer recording.
LRC_OVERRUN_SLACK = 20.0
# How much of the song a file has to cover before it is allowed to win on
# the strength of its title alone. A file that stops a third of the way in
# is usually a fragment, or another song entirely that shares a name.
UNVERIFIED_MIN_COVERAGE = 0.4
# ...and how close its declared length has to be, on that same path.
UNVERIFIED_SECONDS = 4.0

# A separator between two names. Not a space: "Daft Punk" is one artist.
ARTIST_SPLIT = re.compile(
    r"\s*(?:[,;&/／・、×✕+]|\bfeat\.?\b|\bfeaturing\b|\bwith\b|\bvs\.?\b)\s*",
    re.IGNORECASE,
)
# ...except where the script changes across one. Spotify files this act as
# "落日飛車 Sunset Rollercoaster" — one artist under two writing systems,
# and the sources index them separately.
SCRIPT_SEAM = re.compile(
    r"(?<=[぀-ヿ一-鿿가-힣])\s+(?=[A-Za-z])"
    r"|(?<=[A-Za-z])\s+(?=[぀-ヿ一-鿿가-힣])"
)
# A credit carries its own translation about half the time on lrclib:
# "Car, the garden (카더가든)", "브로콜리너마저 (Broccoli, you too?)".
# Both halves are the band, so both are kept as names to try.
BRACKETED = re.compile(r"[\(\[（【]([^\)\]）】]*)[\)\]）】]")

_HAN = re.compile(r"[一-鿿㐀-䶿]")
_KANA = re.compile(r"[぀-ヿ]")
_HANGUL = re.compile(r"[가-힣]")
_CJK_ONLY = re.compile(r"^[぀-ヿ一-鿿가-힣]+$")

# Below this many characters, "one name contains the other" means nothing:
# "car" sits inside "carlyraejepsen". Short names have to match outright,
# or through their reading.
CONTAINS_MIN_LATIN = 4
CONTAINS_MIN_CJK = 2


# --------------------------------------------------------------------------
# Normalising
# --------------------------------------------------------------------------

def title_key(text):
    """A title reduced to what two spellings of the same song agree on.

    Bracketed tails go — "(Remix)", "[Live]", "(feat. …)" — along with a
    trailing " - Remastered 2011" and every separator, so that the same
    song written two ways lands on the same string.

    This is also what gets *asked*, not only what gets compared. The old
    code normalised titles to score them but sent the raw Spotify string
    to the sources, and lrclib does not do the stripping for us: a search
    for "Catchball - guitar version" returns nothing at all, while the
    same search for "Catchball" finds the record.
    """
    text = unicodedata.normalize("NFKC", text or "").casefold()
    text = BRACKETED.sub(" ", text)
    text = re.sub(r"\s[-–—]\s.*$", " ", text)
    text = re.sub(r"\bfeat\.?\b.*$", " ", text)
    text = re.sub(r"\bwith\b.*$", " ", text)
    return re.sub(r"[^0-9a-z぀-ヿ一-鿿가-힣]+", "", text)


def name_key(text):
    """A credit reduced to its letters, keeping every script it is in."""
    return re.sub(r"[^0-9a-z぀-ヿ一-鿿가-힣]+", "",
                  unicodedata.normalize("NFKC", text or "").casefold())


# What goes in brackets after a title is usually a version marker, and a
# bracket holding one of these is not an alternative name for the song.
# Without this list, a track genuinely called "Live" would answer for
# every "… (Live)" in the database.
_DECORATION = re.compile(
    r"^(?:feat\.?|featuring|with|prod\.?|inst\.?|instrumental|live|remix|"
    r"remaster(?:ed)?|acoustic|version|ver\.?|edit|mix|single|ep|album|"
    r"explicit|clean|deluxe|bonus|demo|cover|karaoke|radio|extended|"
    r"original|reprise|interlude|intro|outro|session|\d{4})\b",
    re.IGNORECASE,
)


def title_forms(text):
    """Every form of a title worth comparing as a literal string.

    A bracket after a title is usually a version marker, which is why
    `title_key` throws it away. Sometimes, though, it holds the song's
    other name — lrclib files 너드커넥션's song as

        Good Night Good Dream (좋은 밤 좋은 꿈)

    and Spotify calls it 좋은 밤 좋은 꿈. Stripping the bracket leaves
    "goodnightgooddream" to be compared against "좋은밤좋은꿈", which no
    amount of string comparison will bridge — while the thing inside the
    bracket is the answer, spelled exactly the way we asked.

    So a title is compared as a small set of forms: without its bracket,
    the contents of each bracket that is not a version marker, and the
    whole string. A match on any of them is a literal match, which is a
    much better thing to have than a bridged one.
    """
    norm = unicodedata.normalize("NFKC", text or "")
    forms = []

    def add(value):
        key = name_key(value)
        if key and key not in forms:
            forms.append(key)

    add(title_key(norm))
    for inner in BRACKETED.findall(norm):
        inner = inner.strip()
        if inner and not _DECORATION.match(inner):
            add(inner)
    add(norm)
    return forms


def search_title(text):
    """The title to put in a query: stripped, but still readable words.

    `title_key` throws away the spaces too, which is right for comparing
    and wrong for asking — a search engine wants "little balcony", not
    "littlebalcony".
    """
    text = unicodedata.normalize("NFKC", text or "")
    text = BRACKETED.sub(" ", text)
    text = re.sub(r"\s[-–—]\s.*$", " ", text)
    text = re.sub(r"(?i)\bfeat\.?\b.*$", " ", text)
    return " ".join(text.split()).strip(" -–—·")


def artist_variants(artist):
    """Every spelling of the credit worth asking a source about.

    The whole string first — it is the most specific thing we know — then
    the credit with its parenthetical dropped, then whatever was inside
    the parenthetical, then each name the remainder splits into.

    Order matters on the asking side: a search for the full credit that
    happens to land is a better answer than one for the lead alone. On the
    comparing side order does not matter, because every variant of each
    side is tried against every variant of the other.
    """
    artist = (artist or "").strip()
    if not artist:
        return []

    out = [artist]

    def add(value):
        value = (value or "").strip(" ·-–—")
        if value and value not in out:
            out.append(value)

    inner = BRACKETED.findall(artist)
    bare = BRACKETED.sub(" ", artist)
    if inner:
        add(" ".join(bare.split()))
        for part in inner:
            add(part)

    for base in list(out):
        parts = [p.strip() for p in ARTIST_SPLIT.split(base) if p.strip()]
        if len(parts) == 1:
            parts = [p.strip() for p in SCRIPT_SEAM.split(base) if p.strip()]
        if len(parts) > 1:
            for part in parts:
                add(part)
    return out


# --------------------------------------------------------------------------
# Readings — the bridge between one name's two scripts
# --------------------------------------------------------------------------
#
# Chinese is written two ways and the sources do not agree on which.
# Spotify hands over 我是一隻魚 and 落日飛車; NetEase files 我是一只鱼 and
# 落日飞车. Character by character those are 60% and 50% alike — just under
# the bar — so a track that used to have lyrics stopped having them.
#
# Korean has the same problem one step further out. There is no second
# spelling of 새소년 in Hangul, but Spotify, lrclib and the band's own
# sleeve disagree about whether the act is 새소년 or SE SO NEON, 넬 or
# Nell, 잔나비 or JANNABI. Nothing character-based bridges a script change,
# and for a listener whose library is mostly Korean indie that was most of
# the catalogue.
#
# Both are the same trick: reduce the name to how it is *said*, and compare
# that. The dictionaries for it are already dependencies, for the
# pronunciation guide the overlay can draw.
#
# Kana rules a string out of the Chinese path: Japanese kanji would be read
# as Chinese and could bridge two titles with nothing to do with each other.

_pinyin = None
_romanizer = None


def _han_reading(text):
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


def _hangul_reading(text):
    """How a Korean string is said, or None when it is not Korean."""
    global _romanizer
    if not text or not _HANGUL.search(text):
        return None
    if _romanizer is None:
        try:
            from korean_romanizer.romanizer import Romanizer
            _romanizer = Romanizer
        except ImportError:                     # pragma: no cover
            _romanizer = False
    if not _romanizer:
        return None
    try:
        return re.sub(r"[^0-9a-z]+", "", _romanizer(text).romanize().casefold())
    except Exception:
        return None


def _readings(text):
    """Every way this string might be pronounced, as (script, key) pairs.

    A name can produce two: 혁오 is Korean, and would also parse as Han if
    it were Chinese. Trying both costs nothing and the right one wins.

    The script travels with the key because it decides how forgiving the
    comparison is allowed to be — see `_ko_skeleton`.
    """
    out = []
    for script, reading in (("ko", _hangul_reading(text)),
                            ("zh", _han_reading(text))):
        if reading and not any(reading == key for _, key in out):
            out.append((script, reading))
    if not out:
        plain = name_key(text)
        # An all-Latin name is already its own reading, which is what lets
        # "Nell" meet 넬's "nel".
        if plain and not _CJK_ONLY.match(plain):
            out.append(("latin", plain))
    return out


# Romanising Korean is not a settled thing, and a band's own spelling of
# its name is under no obligation to follow the standard. 혁오 romanises to
# "hyeogo" and the band prints HYUKOH; 쏜애플 is Thornapple. The
# disagreements are systematic rather than random, and always the same few:
#
#   the back vowels      ㅓ ㅡ ㅜ ㅗ  ->  eo / eu / u / o, interchangeably
#   ㅐ against ㅔ                     ->  ae / e
#   plain against aspirate ㄱㄷㅂㅈ    ->  g/k, d/t, b/p, j/ch
#   ㄹ                                ->  r / l
#   the glides in ㅘ ㅝ ㅕ ㅛ          ->  a w or a y that may not be written
#   a decorative final h, as in HYUKOH
#
# Flattening all of those gives a skeleton that "hyeogo" and "hyukoh"
# share, and one that "seonujeonga" shares with 선우정아's own spelling of
# itself, Sunwoojunga. It is deliberately only reached when one side is
# actually Korean, and it is only ever worth 0.9 — a shared skeleton is
# strong evidence that two names are one act, not proof of it.
_KO_DIGRAPHS = (("ch", "j"), ("sh", "s"), ("yeo", "yo"), ("eo", "o"),
                ("eu", "u"), ("ae", "e"), ("oe", "e"), ("ui", "i"))
_KO_LETTERS = str.maketrans({"k": "g", "t": "d", "p": "b", "l": "r",
                             "u": "o"})
_KO_GLIDES = str.maketrans("", "", "wy")


def _ko_skeleton(key):
    out = key
    for pair, into in _KO_DIGRAPHS:
        out = out.replace(pair, into)
    out = out.translate(_KO_LETTERS).translate(_KO_GLIDES)
    out = re.sub(r"h$", "", out)
    return re.sub(r"(.)\1+", r"\1", out)


def _reading_match(a, b, direct):
    """`direct`, raised to what the two names' readings say if they agree.

    `a` is always the side Spotify gave us, and its readings are taken
    first on purpose: pypinyin's tables cost 56MB and 63ms to load, and a
    search for a Korean song routinely turns up Chinese-titled results.
    Reading `a` first means only somebody actually playing Chinese music
    ever pays for the Chinese dictionary.
    """
    ra = _readings(a)
    if not ra:
        return direct
    rb = _readings(b)
    if not rb:
        return direct
    best = direct
    for script_a, x in ra:
        for script_b, y in rb:
            if x == y:
                return 1.0
            if "ko" in (script_a, script_b):
                # Korean romanisations are compared through their
                # skeletons *instead of* letter by letter, not as well as.
                # Letter by letter, "nel" and "noeul" come out 75% alike,
                # which put 넬 and 노을 — two different acts — over the
                # bar; through the skeleton they are "ner" and "nor" and
                # they are not. The same change is what lets 넬 meet
                # Nell, whose "nell" skeletons to "ner" exactly.
                sa, sb = _ko_skeleton(x), _ko_skeleton(y)
                if not sa or not sb:
                    continue
                if sa == sb:
                    best = max(best, 0.9)
                else:
                    best = max(
                        best, difflib.SequenceMatcher(None, sa, sb).ratio())
                continue
            shorter = x if len(x) <= len(y) else y
            if (x in y or y in x) and _contains_ok(shorter):
                best = max(best, 0.9)
            else:
                best = max(best, difflib.SequenceMatcher(None, x, y).ratio())
    return best


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------

def _contains_ok(shorter):
    """Whether "one name sits inside the other" is worth anything here."""
    if _CJK_ONLY.match(shorter):
        return len(shorter) >= CONTAINS_MIN_CJK
    return len(shorter) >= CONTAINS_MIN_LATIN


def _literal_titles(wanted, found):
    """The best any pair of these titles' forms does as plain strings.

    Returns `(score, exact)` — `exact` meaning two forms were the same
    string, which is the one thing the unverified path will accept.
    """
    ours, theirs = title_forms(wanted), title_forms(found)
    best, exact = 0.0, False
    for a in ours:
        for b in theirs:
            if a == b:
                return 1.0, True
            # One inside the other covers "좋은 날" against
            # "좋은 날 (Inst.)", 파도 against "The Wave 파도", and the
            # releases that append a subtitle we did not strip.
            if (a in b or b in a) and _contains_ok(
                    a if len(a) <= len(b) else b):
                best = max(best, 0.9)
            else:
                best = max(best, difflib.SequenceMatcher(None, a, b).ratio())
    return best, exact


def titles_agree(wanted, found):
    """Whether two titles share a form outright, with nothing bridged.

    What the unverified path is allowed to act on. A shared *reading* is
    not enough there: 서울 and "Seoul" read identically, and a German song
    called Seoul is not 터치드's 서울.
    """
    return bool(set(title_forms(wanted)) & set(title_forms(found)))


def title_score(wanted, found):
    """0..1 — how likely these two names are the same song."""
    if not title_key(wanted) and not name_key(wanted):
        return 0.0
    if not title_forms(wanted) or not title_forms(found):
        return 0.0
    direct, _exact = _literal_titles(wanted, found)
    if direct >= 1.0:
        return 1.0
    return _reading_match(wanted, found, direct)


def artist_score(wanted, found):
    """0..1 — how likely these two credits are the same act.

    Compared name by name, so "HYUKOH" answers for
    "HYUKOH; Sunset Rollercoaster" and the other way round. A shared name
    is enough: a split single is still the record we asked for.
    """
    ours = [v for v in artist_variants(wanted) if name_key(v)]
    theirs = [v for v in artist_variants(found) if name_key(v)]
    if not ours or not theirs:
        return 0.0

    our_keys = {name_key(v) for v in ours}
    their_keys = {name_key(v) for v in theirs}
    if our_keys & their_keys:
        return 1.0

    best = 0.0
    for a in ours:
        ka = name_key(a)
        for b in theirs:
            kb = name_key(b)
            shorter = ka if len(ka) <= len(kb) else kb
            if (ka in kb or kb in ka) and _contains_ok(shorter):
                pair = 0.85
            else:
                pair = difflib.SequenceMatcher(None, ka, kb).ratio()
            best = max(best, _reading_match(a, b, pair))
            if best >= 1.0:
                return 1.0
    return best


def album_score(wanted, found):
    """0..1 — how likely these two are the same release, or UNKNOWN.

    Normalised like a title, which takes care of most of the difference
    between a source's spelling and Spotify's: "201" and
    "201 (Special Edition)", "20" and "20 - EP", "Catnip" and
    "Catnip (Deluxe)" all land on the same string.
    """
    if not title_forms(wanted) or not title_forms(found):
        return UNKNOWN
    direct, _exact = _literal_titles(wanted, found)
    if direct >= 1.0:
        return 1.0
    return _reading_match(wanted, found, direct)


def duration_score(wanted, found, last_stamp=0.0):
    """0..1 — how much the declared length agrees, or UNKNOWN.

    Soft on purpose, and never a veto. This field is the least reliable
    thing a source publishes (see the module docstring), so it is allowed
    to order candidates and never to remove one.

    A value the lyrics themselves contradict — 50 seconds declared for a
    file whose last line is stamped at 3:10 — is not treated as evidence
    against the candidate. It is treated as the absence of a number, which
    is what it is.
    """
    if not wanted or not found or found < 2:
        return UNKNOWN
    if last_stamp and found < last_stamp - 5:
        return UNKNOWN
    delta = abs(found - wanted)
    if delta <= 2:
        return 1.0
    if delta <= 5:
        return 0.92
    if delta <= 12:
        return 0.78
    if delta <= 30:
        return 0.55
    if delta <= 90:
        return 0.32
    return 0.15


def lrc_fits(last_stamp, duration):
    """Whether a lyric file could belong to a song this long.

    The only length signal worth a hard rejection, because it is the only
    one that came from somebody who sat down and timed the words. A file
    that is still singing two minutes after the track ended is the wrong
    file — a different arrangement, an album edit, or another song that
    happens to share a name.
    """
    if not last_stamp or not duration:
        return True
    return last_stamp <= duration + LRC_OVERRUN_SLACK


# --------------------------------------------------------------------------
# Choosing
# --------------------------------------------------------------------------

class Candidate:
    """One search result, with whatever of it we have fetched so far.

    `lines` is empty until the lyrics are actually in hand; a candidate can
    be scored and ranked without them, which is the point — it is how the
    list gets narrowed before anything is downloaded.
    """

    __slots__ = ("source", "ident", "title", "artist", "album", "duration",
                 "synced", "lines", "translated", "has_plain", "payload")

    def __init__(self, source, ident=None, title="", artist="", album="",
                 duration=0.0, synced=False, lines=(), translated=(),
                 has_plain=False, payload=None):
        self.source = source
        self.ident = ident
        self.title = title or ""
        self.artist = artist or ""
        self.album = album or ""
        self.duration = float(duration or 0.0)
        self.synced = bool(synced)
        self.lines = list(lines)
        self.translated = list(translated)
        self.has_plain = bool(has_plain)
        self.payload = payload

    @property
    def last_stamp(self):
        return self.lines[-1][0] if self.lines else 0.0

    def __repr__(self):                         # pragma: no cover
        return (f"<Candidate {self.source} {self.artist!r} — {self.title!r} "
                f"[{self.album!r}] {self.duration:.0f}s "
                f"{'synced' if self.synced else 'plain'}>")


class Verdict:
    """How a candidate scored, and on what grounds it was let through.

    `tier` is the part worth reading: 1 means the artist was recognised,
    2 means the album was, 3 means neither and the title and clock carried
    it alone. A caller that wants to be careful can refuse tier 3 — and
    the fetcher does refuse it for anything but an exact, unambiguous
    title, because tier 3 is where wrong lyrics come from.
    """

    __slots__ = ("candidate", "tier", "title", "artist", "album", "duration",
                 "coverage")

    def __init__(self, candidate, tier, title, artist, album, duration,
                 coverage):
        self.candidate = candidate
        self.tier = tier
        self.title = title
        self.artist = artist
        self.album = album
        self.duration = duration
        self.coverage = coverage

    @property
    def confidence(self):
        """One number, for logging and for ordering within a tier."""
        return (self.title * 3 + self.artist * 2.5
                + self.album * 1.5 + self.duration) / 8.0

    def __repr__(self):                         # pragma: no cover
        return (f"<Verdict tier{self.tier} conf={self.confidence:.2f} "
                f"t={self.title:.2f} a={self.artist:.2f} "
                f"b={self.album:.2f} d={self.duration:.2f} "
                f"{self.candidate!r}>")


def judge(want, candidate):
    """Score one candidate against what is playing, or None if it is out.

    `want` is any object with `.artist`, `.title`, `.album` and
    `.duration` — the playback state the overlay was handed.
    """
    title = title_score(want.title, candidate.title)
    if title < TITLE_MIN:
        return None

    last = candidate.last_stamp
    if not lrc_fits(last, want.duration):
        return None

    artist = artist_score(want.artist, candidate.artist)
    album = album_score(want.album, candidate.album)
    duration = duration_score(want.duration, candidate.duration, last)
    coverage = (last / want.duration) if (last and want.duration) else 0.0

    if artist >= ARTIST_MIN:
        tier = 1
    elif album >= ALBUM_MIN:
        tier = 2
    elif title >= TITLE_EXACT:
        tier = 3
    else:
        return None

    return Verdict(candidate, tier, title, artist, album, duration, coverage)


def _unverified_ok(verdict, want):
    """Whether a tier-3 candidate has earned the benefit of the doubt.

    This is the path that used to hand over the wrong song's words. lrclib
    holds seventeen songs called 청춘 and five called 혼자; matching one of
    them on its title and a three-second duration coincidence produces
    lyrics that are wrong, confident and perfectly in time, which is the
    worst thing this app can do.

    So the title has to be exact, the clock has to agree closely, and — if
    the file is in hand — its words have to actually cover the song. The
    ambiguity check in `choose` does the rest.

    "Exact" here means the same string, not the same sound. Everywhere
    else a shared reading is treated as a match, and it should be: it is
    what lets 넬 meet Nell. On this path it let a German song called
    "Seoul" answer for 터치드's 서울, which romanises to exactly that, and
    the overlay sang "Wenn du nachts durch Hongdae gehst" over a Korean
    indie track. A reading is good evidence that two *names* are one act;
    it is not evidence that two songs are one song, because translating a
    title is a thing people do.
    """
    if verdict.title < TITLE_EXACT:
        return False
    if not titles_agree(want.title, verdict.candidate.title):
        return False
    if not want.duration:
        return False
    if verdict.candidate.duration >= 2:
        if abs(verdict.candidate.duration - want.duration) > UNVERIFIED_SECONDS:
            return False
    elif not verdict.candidate.lines:
        # No usable length from either the metadata or the words. On a path
        # with no artist and no album behind it, that is not enough.
        return False
    if verdict.candidate.lines and verdict.coverage < UNVERIFIED_MIN_COVERAGE:
        return False
    return True


def choose(want, candidates, allow_unverified=True):
    """The best of these, or None — plus whether anything had plain lyrics.

    Returns `(verdict_or_None, plain_only)`. `plain_only` says that
    something matching was found but none of it was time-synced, which is
    a different thing to tell the listener than "no lyrics": the overlay
    cannot draw un-timed words without inventing timestamps and drifting
    out of sync, so it says so instead.
    """
    judged = []
    plain_only = False
    for candidate in candidates:
        verdict = judge(want, candidate)
        if verdict is None:
            continue
        if candidate.synced or candidate.lines:
            judged.append(verdict)
        elif candidate.has_plain:
            plain_only = True

    verified = [v for v in judged if v.tier <= 2]
    if verified:
        verified.sort(key=lambda v: (v.tier, -v.confidence,
                                     -len(v.candidate.lines)))
        return verified[0], plain_only

    if not allow_unverified:
        return None, plain_only

    loose = [v for v in judged if v.tier == 3 and _unverified_ok(v, want)]
    if not loose:
        return None, plain_only

    # One song, one answer. If two acts both have a song by this name at
    # about this length, there is no way to tell which is playing, and
    # guessing is how the overlay ends up singing somebody else's words.
    acts = {name_key(v.candidate.artist) for v in loose}
    if len(acts) > 1:
        distinct = []
        for act in acts:
            if not any(artist_score(act, other) >= ARTIST_MIN
                       for other in distinct):
                distinct.append(act)
        if len(distinct) > 1:
            return None, plain_only

    loose.sort(key=lambda v: (-v.confidence, -len(v.candidate.lines)))
    return loose[0], plain_only
