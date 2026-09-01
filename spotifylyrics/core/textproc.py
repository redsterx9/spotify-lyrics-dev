"""Language detection, translation, and romanization of lyric lines."""

import hashlib
import importlib.util
import json
import os
import threading
import time

import requests

from . import paths
from .config import NATIVE_NAMES

TRANSLATE_URL = "https://translate.googleapis.com/translate_a/single"

# Google publishes no free translation API. This is the endpoint its own
# surfaces call, and the `client` value says which surface is asking — each
# one carrying its own rate limit. `gtx` is the value every tutorial on the
# internet names, which is presumably why it is the first to be throttled:
# on this machine it answered 429 to everything while the other two returned
# the same translation without complaint. Trying them in turn is the
# difference between a working translation and a blank line under every
# lyric. Language detection was checked on all three (Spanish and French
# are reported correctly, which is the only case the detector asks about).
TRANSLATE_CLIENTS = ("gtx", "dict-chrome-ex", "at")

# Google publishes no free translation API; `translate_a/single` is the
# endpoint its own web page calls, and it throttles per address. A song is
# several requests, so a listening afternoon reaches the limit and every
# request after that comes back 429 — which used to mean an empty line
# under every lyric, with nothing said about why.
#
# Two things follow from that. Answers are kept on disk, so the same song
# is never paid for twice; and a refusal starts a cooldown that backs off,
# so the app stops asking instead of hammering a door that is shut.
# A cache, so it goes where caches go — which on Windows is Local
# AppData rather than the roaming profile that follows the user
# between machines. Nobody wants a 4000-entry lyric cache copied
# over the network at every login.
CACHE_PATH = os.path.join(paths.cache_dir(), "translations.json")
CACHE_LIMIT = 4000
COOLDOWN_START = 60.0
COOLDOWN_MAX = 900.0

# Why translation last came back empty, for the settings window to show.
ERROR_NONE, ERROR_LIMIT, ERROR_OFFLINE = None, "limit", "offline"
_error = ERROR_NONE
_client = 0                # which of TRANSLATE_CLIENTS answered last
_cooldown_until = 0.0
_cooldown_span = 0.0
_cache = None
_cache_dirty = False
_cache_lock = threading.Lock()


def last_error():
    """`None`, `"limit"` or `"offline"` — why the last translation failed."""
    return _error


def rate_limited_for():
    """Seconds left before the online translator is worth asking again."""
    return max(0.0, _cooldown_until - time.monotonic())


def _load_cache():
    global _cache
    if _cache is not None:
        return _cache
    try:
        with open(CACHE_PATH, encoding="utf-8") as fh:
            stored = json.load(fh)
        _cache = stored if isinstance(stored, dict) else {}
    except (OSError, ValueError):
        _cache = {}
    return _cache


def _cache_key(text, target_lang):
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:20]
    return f"{target_lang}:{digest}"


def _cached(text, target_lang):
    with _cache_lock:
        return _load_cache().get(_cache_key(text, target_lang))


def _remember(text, target_lang, value):
    global _cache_dirty
    if not value:
        return
    with _cache_lock:
        cache = _load_cache()
        cache[_cache_key(text, target_lang)] = value
        _cache_dirty = True


def flush_cache():
    """Write remembered translations out. Cheap when nothing changed."""
    global _cache_dirty
    with _cache_lock:
        if not _cache_dirty or _cache is None:
            return
        cache = _cache
        if len(cache) > CACHE_LIMIT:
            # Nothing here is worth an LRU; the file exists to save a
            # network round trip, and starting over costs one song.
            cache = dict(list(cache.items())[-CACHE_LIMIT // 2:])
            _cache.clear()
            _cache.update(cache)
        _cache_dirty = False
        payload = dict(cache)
    try:
        paths.ensure(CACHE_PATH)
        tmp = CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, CACHE_PATH)
    except OSError:
        pass

# A local model, if the listener happens to run one. Sentence translators
# render a song one line at a time and lose the sense of it — 「埃を払う」
# comes back as "pay the dust". A model that reads the whole song first
# does far better, and it costs nothing and leaves the machine.
LOCAL_URL = "http://localhost:11434"
LOCAL_TIMEOUT = 240
LOCAL_SYSTEM = (
    "You translate song lyrics into {lang}.\n"
    "Input is one line per row, each prefixed with a number and a pipe.\n"
    "Rules:\n"
    "- Reply with the same numbers, same count, one row each: N|translation\n"
    "- Translate the meaning as it works in a song, not word by word.\n"
    "- Read the whole song first; keep imagery and pronouns consistent.\n"
    "- Keep profanity and slang as strong as the original. Do not soften "
    "or censor anything.\n"
    "- Leave a line in {lang} already as it is.\n"
    "- No commentary, no headings, no blank rows."
)

SCRIPT_RANGES = [
    ("ko", [(0xAC00, 0xD7A3), (0x1100, 0x11FF), (0x3130, 0x318F)]),
    ("kana", [(0x3040, 0x309F), (0x30A0, 0x30FF)]),
    ("han", [(0x4E00, 0x9FFF), (0x3400, 0x4DBF)]),
    ("cyrillic", [(0x0400, 0x04FF)]),
    ("arabic", [(0x0600, 0x06FF)]),
    ("thai", [(0x0E00, 0x0E7F)]),
    ("devanagari", [(0x0900, 0x097F)]),
    ("hebrew", [(0x0590, 0x05FF)]),
    ("greek", [(0x0370, 0x03FF)]),
    ("latin", [(0x0041, 0x005A), (0x0061, 0x007A), (0x00C0, 0x024F)]),
]

SCRIPT_LANG = {
    "cyrillic": "ru",
    "arabic": "ar",
    "thai": "th",
    "devanagari": "hi",
    "hebrew": "he",
    "greek": "el",
}


def detect_language(texts):
    """Identify the lyric language by script, falling back to the API.

    Google's free endpoint misreports some CJK text as English, so decide
    from the characters themselves and only ask the API for Latin script,
    where there is no script signal to go on.
    """
    counts = {name: 0 for name, _ in SCRIPT_RANGES}
    total = 0
    for ch in "".join(texts):
        cp = ord(ch)
        for name, ranges in SCRIPT_RANGES:
            if any(lo <= cp <= hi for lo, hi in ranges):
                counts[name] += 1
                total += 1
                break

    if not total:
        return None

    def ratio(name):
        return counts[name] / total

    if ratio("ko") >= 0.15:
        return "ko"
    if counts["kana"] and ratio("kana") + ratio("han") >= 0.10:
        return "ja"
    if ratio("han") >= 0.10:
        return "zh"
    for script, lang in SCRIPT_LANG.items():
        if ratio(script) >= 0.20:
            return lang

    sample = "\n".join(t for t in texts if t.strip())[:400]
    return _translate_chunk(sample, "en")[0] if sample else None


def line_language(text):
    """A single line's language, judged only from its own characters.

    Deliberately script-only: asking the API per line would be far too slow,
    and a lone line rarely carries enough signal for it anyway.
    """
    counts = {name: 0 for name, _ in SCRIPT_RANGES}
    total = 0
    for ch in text:
        cp = ord(ch)
        for name, ranges in SCRIPT_RANGES:
            if any(lo <= cp <= hi for lo, hi in ranges):
                counts[name] += 1
                total += 1
                break

    if total < 2:
        return None
    if counts["ko"] / total >= 0.30:
        return "ko"
    if counts["kana"] / total >= 0.15:
        return "ja"
    if counts["han"] / total >= 0.20:
        return "zh"
    if counts["latin"] / total >= 0.85:
        return "en"
    return None


_local_cache = {"checked": 0.0, "models": []}


def local_models(force=False):
    """Models a local Ollama offers, biggest first, or [] if it is not up.

    Cached briefly: this is asked on every song, and a machine without
    Ollama should not pay a connection refusal each time.
    """
    now = time.monotonic()
    if not force and now - _local_cache["checked"] < 30.0:
        return _local_cache["models"]

    names = []
    try:
        r = requests.get(f"{LOCAL_URL}/api/tags", timeout=1.5)
        if r.status_code == 200:
            found = [
                (m.get("name", ""), m.get("size", 0))
                for m in r.json().get("models", [])
            ]
            # Bigger is the better guess when we know nothing else about them.
            found.sort(key=lambda m: -m[1])
            names = [name for name, _ in found if name]
    except Exception:
        names = []

    _local_cache.update(checked=now, models=names)
    return names


def _translate_locally(texts, target_lang, model):
    """Hand the whole song to a local model at once. None if it misbehaves."""
    lang = NATIVE_NAMES.get(target_lang, target_lang)
    body = "\n".join(f"{i + 1}|{t}" for i, t in enumerate(texts))
    try:
        r = requests.post(
            f"{LOCAL_URL}/api/chat",
            timeout=LOCAL_TIMEOUT,
            json={
                "model": model,
                "stream": False,
                "options": {"temperature": 0.2},
                "messages": [
                    {"role": "system", "content": LOCAL_SYSTEM.format(lang=lang)},
                    {"role": "user", "content": body},
                ],
            },
        )
        if r.status_code != 200:
            return None
        content = r.json().get("message", {}).get("content", "")
    except Exception:
        return None

    out = [""] * len(texts)
    filled = 0
    for row in content.splitlines():
        number, sep, rest = row.partition("|")
        if not sep:
            continue
        try:
            index = int(number.strip()) - 1
        except ValueError:
            continue
        if 0 <= index < len(texts) and not out[index]:
            out[index] = rest.strip()
            filled += 1

    # A model that drifted off the format is worse than no model; the
    # online translator still has the song.
    if filled < len(texts) * 0.8:
        return None
    return out


def translate_lines(texts, target_lang, skip_langs=(), model=None):
    """Translate lines into `target_lang`, preserving blank-line positions.

    Mixed-language lyrics are common — a Mandarin song with English hooks,
    say. Judging the whole song and then translating every line puts a
    Korean gloss under lines the listener already reads, so each line is
    checked against the skip list on its own.
    """
    # Blank lines get swallowed by the batch endpoint and knock the mapping
    # out of alignment, so translate only real lines and index back.
    wanted = [
        (i, t) for i, t in enumerate(texts)
        if t.strip() and line_language(t) not in skip_langs
    ]
    out = [""] * len(texts)

    if model and wanted:
        # The model reads every line, including the ones already in a
        # language the listener knows — that context is what it is for.
        whole = _translate_locally(
            [t for t in texts if t.strip()], target_lang, model
        )
        if whole is not None:
            asked = {i for i, _ in wanted}
            spoken = [i for i, t in enumerate(texts) if t.strip()]
            for position, index in enumerate(spoken):
                if index in asked and position < len(whole):
                    out[index] = whole[position]
                    _remember(texts[index], target_lang, out[index])
            flush_cache()
            return out

    # Lines we already have an answer for cost nothing. This is most of a
    # replay, and on a rate-limited afternoon it is the difference between
    # a song that reads and a song of blank lines.
    remaining = []
    for index, text in wanted:
        hit = _cached(text, target_lang)
        if hit:
            out[index] = hit
        else:
            remaining.append((index, text))

    pos = 0
    for chunk in _chunk_lines([t for _, t in remaining]):
        _, translated = _translate_chunk("\n".join(chunk), target_lang)
        if translated is not None and len(translated) == len(chunk):
            for (idx, source), value in zip(remaining[pos:pos + len(chunk)],
                                            translated):
                out[idx] = value.strip()
                _remember(source, target_lang, out[idx])
        pos += len(chunk)

    flush_cache()
    return out


def _chunk_lines(texts, limit=1200):
    chunk, size = [], 0
    for text in texts:
        if chunk and size + len(text) + 1 > limit:
            yield chunk
            chunk, size = [], 0
        chunk.append(text)
        size += len(text) + 1
    if chunk:
        yield chunk


def _translate_chunk(text, target_lang):
    """Ask each client in turn; the cooldown starts only if all refuse."""
    global _error, _client, _cooldown_until, _cooldown_span

    if time.monotonic() < _cooldown_until:
        # Every door was shut last time. Knocking again only pushes the
        # limit further out.
        return None, None

    refused = False
    for step in range(len(TRANSLATE_CLIENTS)):
        client = TRANSLATE_CLIENTS[(_client + step) % len(TRANSLATE_CLIENTS)]
        try:
            r = requests.get(
                TRANSLATE_URL,
                params={"client": client, "sl": "auto", "tl": target_lang,
                        "dt": "t", "q": text},
                timeout=10,
                headers={"User-Agent": "Mozilla/5.0"},
            )
        except Exception:
            _error = ERROR_OFFLINE
            return None, None

        if r.status_code == 429:
            refused = True
            continue                    # this one is throttled; try the next
        if r.status_code != 200:
            _error = ERROR_OFFLINE
            return None, None
        try:
            data = r.json()
        except ValueError:
            _error = ERROR_OFFLINE
            return None, None

        # This one answered. Start from it next time rather than walking
        # past a throttled client on every single chunk.
        _client = TRANSLATE_CLIENTS.index(client)
        _cooldown_span = 0.0
        _cooldown_until = 0.0
        _error = ERROR_NONE

        lang = data[2] if len(data) > 2 else None
        if not data or not data[0]:
            return lang, None
        joined = "".join(seg[0] for seg in data[0] if seg and seg[0])
        return lang, joined.split("\n")

    if refused:
        _cooldown_span = min(
            COOLDOWN_MAX, max(COOLDOWN_START, _cooldown_span * 2)
        )
        _cooldown_until = time.monotonic() + _cooldown_span
        _error = ERROR_LIMIT
    return None, None


def romanize_lines(texts, lang):
    """Return a pronunciation guide per line, or None if unsupported."""
    romanizer = romanizer_for(lang)
    if romanizer is None:
        return None
    out = []
    for text in texts:
        if not text.strip():
            out.append("")
            continue
        try:
            out.append(romanizer(text))
        except Exception:
            out.append("")
    return out


# Scripts a general transliterator handles usefully.
GENERIC_ROMANIZABLE = (
    "ru", "uk", "bg", "sr", "el", "th", "ar", "he", "hi", "fa",
    "bn", "ta", "ur", "ne", "si", "mn",
)


# Particles are written one way and said another. These two are the ones
# everybody trips over, and they are the whole point of a reading guide.
JA_PARTICLE_SOUND = {"は": "wa", "へ": "e"}

# Kana that stand on their own as particles. Everything else in kana is the
# tail of the word before it and must not be pushed away with a space.
JA_PARTICLES = frozenset((
    "は", "が", "を", "に", "へ", "と", "で", "も", "の", "や", "か", "ね",
    "よ", "な", "さ", "ぞ", "ぜ", "わ", "ば", "から", "まで", "より", "ので",
    "のに", "けど", "でも", "こそ", "しか", "だけ", "ほど", "さえ", "など",
    "とか", "くらい", "ぐらい",
))

# pykakasi reads a lone 君 as the name suffix. In a lyric it is "you".
JA_READING_FIX = {"君": "kimi"}

# Case particles. A kana run that opens with one of these is a new phrase,
# not the tail of the word before it.
JA_PHRASE_STARTS = frozenset("がをにはへともので")
# Past this length a kana run is its own words — pykakasi hands back whole
# unsegmented phrases sometimes, and gluing one to the previous word makes
# an unreadable snake.
JA_TAIL_MAX = 5

_HIRAGANA = range(0x3041, 0x309F)
_JAPANESE_BLOCKS = ((0x3041, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF))


def _all_kana_tail(text):
    return bool(text) and all(ord(ch) in _HIRAGANA for ch in text)


def _has_japanese(text):
    return any(
        any(low <= ord(ch) <= high for low, high in _JAPANESE_BLOCKS)
        for ch in text
    )


def _japanese_pieces(kks, text):
    """pykakasi's pieces, with a leading particle pulled off a long run.

    pykakasi gives up on a stretch of kana and returns it whole, so
    「がある事を」 arrived as one lump and read "gaarukotowo". We cannot
    segment Japanese properly here, but the particle it opens with is the
    part a singer needs set apart, and that much is safe to take.
    """
    for part in kks.convert(text):
        original = part.get("orig", "")
        roman = part.get("hepburn", "")
        if (_all_kana_tail(original) and len(original) > JA_TAIL_MAX
                and original[0] in JA_PHRASE_STARTS):
            head, rest = original[0], original[1:]
            yield head, JA_PARTICLE_SOUND.get(head, _hepburn(kks, head)), True
            # What follows the particle begins a phrase; it must not be
            # glued back onto it by the okurigana rule below.
            for i, piece in enumerate(_japanese_pieces(kks, rest)):
                yield (piece[0], piece[1], True) if i == 0 else piece
            continue
        yield original, roman, False


def _hepburn(kks, text):
    return "".join(p.get("hepburn", "") for p in kks.convert(text))


def _romanize_japanese(kks, text):
    """Hepburn with the words held together and the particles let go.

    pykakasi hands back one piece per chunk it recognises, which splits a
    verb from its ending — 行き|ます came out "iki masu" — while a particle
    like は kept its spelling instead of its sound. Both make a line
    unsingable, which is the only thing the guide is for.
    """
    words = []
    borrowed = False              # was the last piece plain Latin text?
    for original, roman, standalone in _japanese_pieces(kks, text):
        if not original.strip():
            words.append("")      # a real space in the lyric; break the word
            borrowed = False
            continue
        roman = roman.strip()
        if not roman:
            continue

        # Latin words come back in fragments — "café" arrives as "caf"
        # and "é" — and they are not Japanese to be spaced apart.
        if not _has_japanese(original):
            if borrowed and words and words[-1]:
                words[-1] += roman
            else:
                words.append(roman)
            borrowed = True
            continue
        # An okurigana tail belongs to a Japanese word, never to the Latin
        # one before it: "OK だよ" is two words, not "OKdayo".
        after_japanese = not borrowed
        borrowed = False
        roman = JA_READING_FIX.get(original, JA_PARTICLE_SOUND.get(original, roman))

        joins = (
            not standalone
            and after_japanese
            and words and words[-1]
            and _all_kana_tail(original)
            and original not in JA_PARTICLES
            and len(original) <= JA_TAIL_MAX
            and original[0] not in JA_PHRASE_STARTS
        )
        if not joins:
            words.append(roman)
            continue

        # A small つ is not a syllable, it is the next consonant said twice;
        # pykakasi spells it "tsu" because on its own that is what it is.
        held = words[-1]
        if held.endswith("tsu") and roman:
            held = held[:-3] + roman[0]
        words[-1] = held + roman

    return " ".join(w for w in words if w)


def _romanizer_for(lang):
    if lang == "ja":
        try:
            import pykakasi
        except ImportError:
            return None
        kks = pykakasi.kakasi()
        return lambda t: _romanize_japanese(kks, t)

    if lang == "zh":
        try:
            from pypinyin import pinyin, Style
        except ImportError:
            return None
        return lambda t: " ".join(item[0] for item in pinyin(t, style=Style.TONE))

    if lang == "ko":
        try:
            from korean_romanizer.romanizer import Romanizer
        except ImportError:
            return None
        return lambda t: Romanizer(t).romanize()

    # Everything else falls back to a general transliterator. It is rougher
    # than the language-specific ones, but "Ya tebya lyublyu" still beats
    # showing nothing for Cyrillic, Greek, Thai and the rest.
    if lang in GENERIC_ROMANIZABLE:
        try:
            from anyascii import anyascii
        except ImportError:
            return None
        return anyascii

    return None


# Which module each language needs, so we can answer "is it available?"
# without paying to load it.
ROMANIZER_MODULE = {
    "ja": "pykakasi",
    "zh": "pypinyin",
    "ko": "korean_romanizer",
}
_romanizer_cache = {}


def available_romanizers():
    """Languages we could romanise, without loading a single dictionary.

    Asking by importing cost 170MB at startup — pykakasi and pypinyin read
    big tables in — and it was asked only to print a number in the settings
    window. Someone who listens to Korean and English should never pay for
    the Japanese dictionary.
    """
    candidates = ("ja", "zh", "ko") + tuple(GENERIC_ROMANIZABLE)
    found = set()
    for lang in candidates:
        module = ROMANIZER_MODULE.get(lang, "anyascii")
        if importlib.util.find_spec(module) is not None:
            found.add(lang)
    return found


def romanizer_for(lang):
    """The romanizer for `lang`, built once and kept.

    Building pykakasi's converter is not free either, and a song asks for
    the same language on every line.
    """
    if lang not in _romanizer_cache:
        _romanizer_cache[lang] = _romanizer_for(lang)
    return _romanizer_cache[lang]
