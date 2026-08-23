"""Text colouring: gradient fills and light/dark adaptation."""

import colorsys
import math
import hashlib
import io

import requests
from AppKit import (
    NSBezierPath,
    NSBitmapImageRep,
    NSCalibratedRGBColorSpace,
    NSColor,
    NSColorSpace,
    NSGradient,
    NSGraphicsContext,
    NSImage,
)
from Foundation import NSMakePoint, NSMakeRect, NSMakeSize

_album_cache = {}

# Pattern images are big — a wide lyric line at Retina scale is most of a
# megabyte — and since the phase moves every frame, yesterday's images are
# never asked for again. So this is a one-frame memo, not a cache: it exists
# only so the several lines sharing a frame draw one image between them, and
# the overlay empties it as soon as the phase moves on.
_gradient_cache = {}


def drop_gradient_cache():
    _gradient_cache.clear()


def parse_hex(value, fallback=(1.0, 1.0, 1.0)):
    value = (value or "").lstrip("#")
    if len(value) != 6:
        return fallback
    try:
        return tuple(int(value[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    except ValueError:
        return fallback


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


def album_colors(url):
    """Up to three distinct key colours from the album artwork."""
    if url in _album_cache:
        return _album_cache[url]

    result = None
    try:
        from PIL import Image

        data = requests.get(url, timeout=8).content
        image = Image.open(io.BytesIO(data)).convert("RGB").resize((64, 64))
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


def sub_color(stops, dark_background, glass=False):
    """The quiet colour a sub-line is set in.

    Drawn from the song's palette so it still belongs to the track, but
    desaturated and held short of the lyric's brightness so the eye reaches
    the sung line first.
    """
    base = stops[0] if stops else (1.0, 1.0, 1.0)
    hue, sat, val = colorsys.rgb_to_hsv(*base)
    muted = colorsys.hsv_to_rgb(hue, sat * SUB_SATURATION, val)
    level = SUB_DARK_LEVEL if dark_background else SUB_LIGHT_LEVEL
    return solid_color(_at_luminance(muted, level, glass, boost=False))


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


def gradient_color(width, height, stops, angle=0.0, style="linear", phase=0.0):
    """An NSColor that paints text with a multi-stop gradient.

    A pattern image sized to the label maps one-to-one onto it, so the
    gradient runs across the text instead of tiling. `phase` slides the
    ramp along that width, which is what makes the flowing style move.
    """
    width = max(int(width), 1)
    height = max(int(height), 1)
    phase = phase % 1.0
    key = (
        width, height, round(angle, 1), style, round(phase, 3),
        tuple(round(c, 3) for rgb in stops for c in rgb),
    )
    cached = _gradient_cache.get(key)
    if cached is not None:
        return cached

    if len(stops) < 2:
        return solid_color(stops[0]) if stops else NSColor.whiteColor()

    # One pixel per point, not one per Retina pixel. `lockFocus` would give
    # a backing at the screen's scale — four times the pixels to fill and to
    # hold — and a gradient has nothing to put in them. Drawn into a rep of
    # exactly this size, the same image costs a quarter as much.
    bitmap = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, width, height, 8, 4, True, False, NSCalibratedRGBColorSpace, 0, 0
    )
    if bitmap is None:
        return solid_color(stops[0])
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(
        NSGraphicsContext.graphicsContextWithBitmapImageRep_(bitmap)
    )
    rect = NSMakeRect(0, 0, width, height)

    if style == "radial":
        gradient = NSGradient.alloc().initWithColors_(_ns_colors(stops))
        gradient.drawInRect_relativeCenterPosition_(
            rect, NSMakePoint(RADIAL_CENTER_X, 0.0)
        )
    elif style == "flow":
        # Sample a closed loop of the palette at the current phase. Drawing
        # an oversized gradient and sliding it instead leaves flat stretches
        # where the ramp runs off the edge, which reads as standing still.
        NSGradient.alloc().initWithColors_(
            cyclic_colors(stops, phase)
        ).drawInRect_angle_(rect, angle)
    elif style == "spin":
        # The colours hold still and the axis turns instead. Reads as the
        # light moving around the words rather than through them.
        NSGradient.alloc().initWithColors_(_ns_colors(stops)).drawInRect_angle_(
            rect, angle + phase * 360.0
        )
    elif style == "pulse":
        # One soft core that swells and settles, its colour walking the
        # palette as it goes. Cycling a full ramp radially instead drew
        # forty-odd concentric bands — a dartboard behind the words.
        # Core and edge sit on opposite sides of the palette loop, so the
        # pulse keeps its contrast as it walks. Pinning the edge to the
        # darkest colour instead washed the whole line into that one tone.
        loop = list(stops) + [stops[0]]
        core = _sample(loop, phase)
        edge = _sample(loop, (phase + 0.5) % 1.0)
        swell = 0.5 - 0.5 * math.cos(phase * 2.0 * math.pi)
        mid = PULSE_MIN + (PULSE_MAX - PULSE_MIN) * swell
        NSGradient.alloc().initWithColors_atLocations_colorSpace_(
            [
                NSColor.colorWithCalibratedRed_green_blue_alpha_(*core, 1.0),
                NSColor.colorWithCalibratedRed_green_blue_alpha_(
                    *_blend(core, edge, 0.5), 1.0
                ),
                NSColor.colorWithCalibratedRed_green_blue_alpha_(*edge, 1.0),
            ],
            [0.0, mid, 1.0],
            NSColorSpace.sRGBColorSpace(),
        ).drawInRect_relativeCenterPosition_(rect, NSMakePoint(0.0, 0.0))
    elif style == "aurora":
        # The YouTube Music look: soft blobs of the palette drifting over
        # the darkest colour, each on its own slow Lissajous path.
        base = min(stops, key=sum)
        solid_color(base).setFill()
        NSBezierPath.fillRect_(rect)
        turn = phase * 2.0 * math.pi
        for i, stop in enumerate(c for c in stops if c is not base):
            fx, fy, off = AURORA_PATHS[i % len(AURORA_PATHS)]
            cx = 0.5 + 0.42 * math.sin(turn * fx + off)
            cy = 0.4 * math.sin(turn * fy + off * 1.7)
            NSGradient.alloc().initWithStartingColor_endingColor_(
                NSColor.colorWithCalibratedRed_green_blue_alpha_(*stop, 0.95),
                NSColor.colorWithCalibratedRed_green_blue_alpha_(*stop, 0.0),
            ).drawInRect_relativeCenterPosition_(
                rect, NSMakePoint(cx * 2.0 - 1.0, cy)
            )
    elif style == "shimmer":
        # The palette holds still; a soft band of its own light sweeps
        # across, the way polished UI text catches a passing lamp.
        NSGradient.alloc().initWithColors_(_ns_colors(stops)).drawInRect_angle_(
            rect, angle
        )
        centre = (phase * (1.0 + 2 * SHIMMER_WIDTH)) - SHIMMER_WIDTH
        glow = _lighten(_sample(list(stops) + [stops[0]], max(0.0, min(centre, 1.0))))
        lo = max(0.0, centre - SHIMMER_WIDTH)
        hi = min(1.0, centre + SHIMMER_WIDTH)
        if hi - lo > 0.01:
            band = NSGradient.alloc().initWithColors_atLocations_colorSpace_(
                [
                    NSColor.colorWithCalibratedRed_green_blue_alpha_(*glow, 0.0),
                    NSColor.colorWithCalibratedRed_green_blue_alpha_(*glow, 0.65),
                    NSColor.colorWithCalibratedRed_green_blue_alpha_(*glow, 0.0),
                ],
                [lo, max(lo, min(centre, hi)), hi],
                NSColorSpace.sRGBColorSpace(),
            )
            band.drawInRect_angle_(rect, angle)
    elif style == "wave":
        # The ramp slides while the whole gradient leans side to side, like
        # light through water. Both parts run exactly one cycle per phase —
        # at half a cycle the colours were mid-slide when the phase wrapped,
        # and the whole line jumped.
        turn = phase * 2.0 * math.pi
        NSGradient.alloc().initWithColors_(
            cyclic_colors(stops, phase)
        ).drawInRect_angle_(rect, angle + WAVE_SWAY * math.sin(turn))
    elif style == "breathe":
        # The palette drifts toward its own average and blooms back apart —
        # the colours inhale together and exhale into place.
        mean = tuple(sum(c[i] for c in stops) / len(stops) for i in range(3))
        breath = 0.5 - 0.5 * math.cos(phase * 2.0 * math.pi)
        blended = [
            tuple(c[i] + (mean[i] - c[i]) * breath * 0.85 for i in range(3))
            for c in stops
        ]
        NSGradient.alloc().initWithColors_(_ns_colors(blended)).drawInRect_angle_(
            rect, angle
        )
    elif style == "orbit":
        # One soft blob of colour travelling a slow ellipse under the text —
        # the closest of these to the drifting mesh YouTube Music uses.
        turn = phase * 2.0 * math.pi
        NSGradient.alloc().initWithColors_(
            _ns_colors(stops)
        ).drawInRect_relativeCenterPosition_(
            rect,
            NSMakePoint(ORBIT_X * math.cos(turn), ORBIT_Y * math.sin(turn)),
        )
    else:
        NSGradient.alloc().initWithColors_(_ns_colors(stops)).drawInRect_angle_(
            rect, angle
        )

    NSGraphicsContext.restoreGraphicsState()
    image = NSImage.alloc().initWithSize_(NSMakeSize(width, height))
    image.addRepresentation_(bitmap)

    color = NSColor.colorWithPatternImage_(image)
    if len(_gradient_cache) > 32:
        _gradient_cache.clear()
    _gradient_cache[key] = color
    return color


FLOW_SAMPLES = 48

_ramp_cache = {}


def cyclic_colors(stops, phase, samples=FLOW_SAMPLES):
    """`_cyclic_ramp` as NSColors, memoised.

    Every visible line asks for the same ramp at the same phase on the same
    frame, and building 49 NSColors each time was pure repetition.
    """
    key = (tuple(stops), round(phase, 5), samples)
    hit = _ramp_cache.get(key)
    if hit is not None:
        return hit
    value = _ns_colors(_cyclic_ramp(stops, phase, samples))
    if len(_ramp_cache) > 64:
        _ramp_cache.clear()
    _ramp_cache[key] = value
    return value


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


def _ns_colors(stops):
    return [
        NSColor.colorWithCalibratedRed_green_blue_alpha_(*rgb, 1.0) for rgb in stops
    ]


def solid_color(rgb):
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(*rgb, 1.0)
