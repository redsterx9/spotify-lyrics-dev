"""Colour: what the words are painted with, before anyone paints them.

Split out of the old `palette` module, which held this maths together with
the AppKit calls that turn it into something you can fill glyphs with.
Everything here is arithmetic on plain `(r, g, b)` floats in 0..1 — album
extraction, the readability bands, the seamless ramp the flowing styles
walk, and the per-track shape lottery. None of it knows what a colour
object is on either system.

The platform half is small by comparison: take these tuples, make a brush.
That lives in `mac/painting.py` and `win/painting.py`, and it is the only
place either toolkit is named.
"""

import colorsys
import hashlib
import io
import math

import requests

_album_cache = {}


def parse_hex(value, fallback=(1.0, 1.0, 1.0)):
    value = (value or "").lstrip("#")
    if len(value) != 6:
        return fallback
    try:
        return tuple(int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return fallback


def to_hex(rgb):
    """The other direction, for the settings window's colour well."""
    return "#" + "".join(
        f"{max(0, min(255, int(round(c * 255)))):02X}" for c in rgb[:3]
    )


MAX_KEY_COLORS = 5
HUE_DISTINCT = 0.05
RADIAL_CENTER_X = 0.55

# Styles whose look depends on `phase`, so the overlay knows to keep
# repainting them. The rest are drawn once per song and left alone.
ANIMATED_STYLES = (
    "flow", "spin", "pulse", "orbit", "breathe", "aurora", "shimmer", "wave",
)
# Styles that read the shared clock at their own pace. A full turn per cycle
# made spin whip around at ~160°/s — mechanical, not ambient. Fractional
# factors are safe because the exact phase accumulates without wrapping.
STYLE_CLOCK = {
    "spin": 0.22, "breathe": 0.6, "aurora": 0.35, "wave": 0.45, "orbit": 0.6,
}
# One Lissajous path per palette slot. The frequencies MUST be whole
# numbers: the phase wraps 1 → 0 every cycle, and a fractional frequency
# lands somewhere else on the curve at the wrap, which shows as a lurch.
# Different integer pairs still read as weather rather than as a mechanism;
# the offsets keep the blobs from setting off together.
AURORA_PATHS = [
    (1, 2, 0.0), (2, 3, 2.1), (3, 1, 4.2), (1, 3, 1.3), (2, 1, 3.4),
]
# The sweeping highlight: half a palette-lightness above the base, narrow,
# and never pure white — a lamp passing over the words, not a glare.
SHIMMER_WIDTH = 0.18
WAVE_SWAY = 16.0  # degrees of side-to-side lean
# How far the pulse's core reaches at its smallest and largest.
PULSE_MIN, PULSE_MAX = 0.30, 0.85
# How far the orbiting centre wanders. Past this the bright part slides
# clean off the text and the line just dims.
ORBIT_X, ORBIT_Y = 0.55, 0.40


def _artwork_source(where):
    """Open the artwork, whether it arrived as a URL or as a file.

    macOS gets a URL out of Spotify and nothing at all out of Music.
    Windows gets no URL from either, and the picture itself from both — its
    now-playing service hands over a thumbnail stream, which the player
    backend writes to the cache and names here. Rather than teach the
    caller which kind of place its artwork lives in, this takes both: a
    path is a path, and anything else is fetched.
    """
    if where and not str(where).startswith(("http://", "https://")):
        with open(where, "rb") as fh:
            data = fh.read()
    else:
        data = requests.get(where, timeout=8).content
    # Read into memory either way rather than handing PIL a live file: the
    # decoder holds whatever it is given until the image is closed, and a
    # handle per track leaks quietly in a process that stays open all day.
    return io.BytesIO(data)


def album_colors(url):
    """Up to three distinct key colours from the album artwork.

    `url` is an http(s) address on macOS and a path into the artwork cache
    on Windows; see `_artwork_source`. Either way the answer is memoised
    against it, so a track's colours are extracted once however long it
    plays for.
    """
    if url in _album_cache:
        return _album_cache[url]

    result = None
    try:
        from PIL import Image

        image = Image.open(_artwork_source(url)).convert("RGB").resize((64, 64))
        quantized = image.quantize(colors=16, method=Image.Quantize.FASTOCTREE)
        pal = quantized.getpalette()
        entries = sorted(quantized.getcolors() or [], reverse=True)

        picks = []
        for _, index in entries:
            rgb = tuple(c / 255.0 for c in pal[index * 3:index * 3 + 3])
            lum = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
            spread = max(rgb) - min(rgb)
            # Skip near-white/near-black and washed-out greys.
            if not (0.10 < lum < 0.94 and spread > 0.08):
                continue
            hue = colorsys.rgb_to_hsv(*rgb)[0]
            # Keep the palette varied instead of three shades of one colour.
            if any(_hue_gap(hue, colorsys.rgb_to_hsv(*p)[0]) < HUE_DISTINCT
                   for p in picks):
                continue
            picks.append(rgb)
            if len(picks) == MAX_KEY_COLORS:
                break

        if picks:
            result = tuple(picks)
    except Exception:
        result = None

    _album_cache[url] = result
    return result


def _hue_gap(a, b):
    diff = abs(a - b) % 1.0
    return min(diff, 1.0 - diff)


# Stand-in colours when a track has no usable artwork.
DEFAULT_STOPS = [
    (0.98, 0.62, 0.42),
    (0.94, 0.44, 0.55),
    (0.55, 0.45, 0.88),
]

# Brightness bands the palette is spread across, so the colours stay apart
# from each other while staying clear of the backdrop. Glass supplies its own
# separation, so the text there can sit closer to the album's real colours.
PLAIN_DARK_BAND = (0.62, 0.95)
PLAIN_LIGHT_BAND = (0.06, 0.30)
# The ceiling used to be 0.97, which is very nearly white — and a colour
# forced that bright has no saturation left to give. Holding the top of the
# band lower costs a little contrast and buys back the album's actual hues,
# which is the whole reason the colour comes from the artwork at all.
GLASS_DARK_BAND = (0.50, 0.88)
GLASS_LIGHT_BAND = (0.10, 0.44)

# A pronunciation or a translation is there to be glanced at, not read
# first. Given the same gradient and the same weight as the lyric above it,
# it competes with that lyric — three lines of equal voice, all speaking at
# once. These hold it to one flat colour off the song's own palette, at a
# brightness inside the lyric's band rather than beside it.
SUB_SATURATION = 0.42
SUB_DARK_LEVEL = 0.66
SUB_LIGHT_LEVEL = 0.34


_stops_cache = {}


def gradient_stops(dark_background, source, custom_hex, album_url, glass=False):
    """The colours the text ramps through, in order.

    Memoised: this answer only moves when the song or the settings do, but
    it was being recomputed for every line on every frame — and it walks
    the palette hunting luminances, which is not free.
    """
    key = (bool(dark_background), source, custom_hex, album_url, bool(glass))
    hit = _stops_cache.get(key)
    if hit is not None:
        return hit
    value = _gradient_stops(dark_background, source, custom_hex, album_url, glass)
    if len(_stops_cache) > 64:
        _stops_cache.clear()
    _stops_cache[key] = value
    return value


def _gradient_stops(dark_background, source, custom_hex, album_url, glass):
    if source == "custom":
        base = parse_hex(custom_hex)
        hue, sat, val = colorsys.rgb_to_hsv(*base)
        stops = [
            base,
            colorsys.hsv_to_rgb((hue + 0.06) % 1.0, sat, val),
        ]
    elif source == "album" and album_url:
        stops = list(album_colors(album_url) or [])
    else:
        stops = []

    if not stops:
        if source == "auto":
            # The one setting that asks for no colour of its own.
            if dark_background:
                return [(1.0, 1.0, 1.0), (0.82, 0.86, 0.95)]
            return [(0.06, 0.07, 0.09), (0.18, 0.19, 0.24)]
        # Album art missing or still loading. Two near-identical greys read
        # as a plain fill, so stand in with a real ramp until it arrives.
        stops = list(DEFAULT_STOPS)

    if len(stops) == 1:
        hue, sat, val = colorsys.rgb_to_hsv(*stops[0])
        stops.append(colorsys.hsv_to_rgb((hue + 0.06) % 1.0, sat, val))
    return _fit_palette(stops, dark_background, glass)


def _fit_palette(stops, dark_background, glass):
    """Spread the palette across a readable brightness band.

    Clamping every colour to one brightness ceiling — which is what a
    per-colour fit does on a white desktop — collapses them into the same
    dark tone and the gradient stops reading as a gradient. Remapping the
    set keeps the distance between the colours intact. A glass pill already
    separates the text from the desktop, so it gets a wider, livelier band.
    """
    if glass:
        low, high = GLASS_DARK_BAND if dark_background else GLASS_LIGHT_BAND
    else:
        low, high = PLAIN_DARK_BAND if dark_background else PLAIN_LIGHT_BAND

    lums = [_luminance(rgb) for rgb in stops]
    src_lo, src_hi = min(lums), max(lums)
    span = src_hi - src_lo

    out = []
    for rgb, lum in zip(stops, lums):
        share = (lum - src_lo) / span if span > 0.01 else 0.5
        out.append(_at_luminance(rgb, low + share * (high - low), glass))
    return out


def _luminance(rgb):
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def sub_rgb(stops, dark_background, glass=False):
    """The quiet colour a sub-line is set in.

    Drawn from the song's palette so it still belongs to the track, but
    desaturated and held short of the lyric's brightness so the eye reaches
    the sung line first.

    Hands back a plain tuple. It used to return a finished NSColor, which
    is the one line in this whole file that could not have crossed to
    another system — so the wrapping moved out to the platform and the name
    changed with it, rather than a familiar name quietly meaning something
    new.
    """
    base = stops[0] if stops else (1.0, 1.0, 1.0)
    hue, sat, val = colorsys.rgb_to_hsv(*base)
    muted = colorsys.hsv_to_rgb(hue, sat * SUB_SATURATION, val)
    level = SUB_DARK_LEVEL if dark_background else SUB_LIGHT_LEVEL
    return _at_luminance(muted, level, glass, boost=False)


def _at_luminance(rgb, target, glass, boost=True):
    """Restate a colour at a given brightness, keeping its hue."""
    hue, sat, val = colorsys.rgb_to_hsv(*rgb)
    if boost and sat > 0.05:
        # Glass — and the plate that stands in for it on a light desktop —
        # separates the words from whatever is behind them, so the colour
        # does not have to be safe. It can be the colour the record is.
        sat = min(1.0, sat * (1.55 if glass else 1.15) + 0.05)

    low, high = 0.02, 1.0
    for _ in range(24):  # bisect on value, which is monotonic in luminance
        val = (low + high) / 2
        out = colorsys.hsv_to_rgb(hue, sat, val)
        if _luminance(out) < target:
            low = val
        else:
            high = val

    out = colorsys.hsv_to_rgb(hue, sat, (low + high) / 2)
    if _luminance(out) < target - 0.05:
        # Fully saturated hues cannot get bright enough; pale them instead.
        while sat > 0.05 and _luminance(out) < target - 0.02:
            sat = max(0.0, sat - 0.05)
            out = colorsys.hsv_to_rgb(hue, sat, 1.0)
    return out




FLOW_SAMPLES = 48


def cyclic_rgb(stops, phase, samples=FLOW_SAMPLES):
    """`_cyclic_ramp`, memoised, still as plain tuples.

    Every visible line asks for the same ramp at the same phase on the same
    frame, so building it once a frame rather than once a line is most of
    what makes the animated styles affordable. The colour *objects* are
    cached one layer further out, by whichever toolkit is drawing.
    """
    key = (tuple(stops), round(phase, 5), samples)
    hit = _ramp_cache.get(key)
    if hit is not None:
        return hit
    value = _cyclic_ramp(stops, phase, samples)
    if len(_ramp_cache) > 64:
        _ramp_cache.clear()
    _ramp_cache[key] = value
    return value


_ramp_cache = {}


def _cyclic_ramp(stops, phase, samples=FLOW_SAMPLES):
    """Evenly spaced colours around a seamless loop, rotated by `phase`."""
    loop = list(stops) + list(reversed(stops))  # ends meet, so it can cycle
    return [
        _sample(loop, (i / samples + phase) % 1.0) for i in range(samples + 1)
    ]


def _sample(loop, t):
    span = len(loop) - 1
    place = t * span
    low = min(int(place), span - 1)
    frac = place - low
    a, b = loop[low], loop[low + 1]
    return tuple(a[i] + (b[i] - a[i]) * frac for i in range(3))


# Gradients run the way the words are read, give or take this much tilt.
READING_TILT = 22.0


def random_shape(seed, pool):
    """Pick a gradient look for one track, from the styles the user allows.

    Seeded by the track so it never changes mid-song, but the next song
    almost certainly draws something else.
    """
    digest = hashlib.md5((seed or "").encode("utf-8")).digest()
    choices = list(pool) or ["linear"]
    # Keep the ramp running the way the words are read; a gradient that
    # travels right-to-left fights the eye.
    tilt = (digest[1] / 255.0 - 0.5) * 2 * READING_TILT
    return {
        "style": choices[digest[0] % len(choices)],
        "angle": tilt,
        "rotate": digest[2],
        "reverse": bool(digest[3] & 1),
    }


def arrange(stops, shape):
    """Order the colours the way this track's shape asks for."""
    if not stops:
        return stops
    ordered = list(stops)
    if shape.get("reverse"):
        ordered.reverse()
    turn = shape.get("rotate", 0) % len(ordered)
    return ordered[turn:] + ordered[:turn]


def _blend(a, b, t):
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def _lighten(rgb, lift=0.45):
    return tuple(c + (1.0 - c) * lift for c in rgb)


