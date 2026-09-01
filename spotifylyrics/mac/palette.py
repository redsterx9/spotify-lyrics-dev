"""Turning the shared colour maths into something AppKit can fill glyphs with.

The arithmetic — which colours, at what brightness, in what order — moved to
`core.colors`, because none of it needed a Mac. What is left is the part
that does: an NSColor per stop, an NSGradient per style, and the pattern
image that makes a gradient run *across* a line of text rather than tile
inside it.

Everything `core.colors` exports is re-exported from here, so the call
sites that have always said `palette.gradient_stops(...)` still do.
"""

import math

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

from ..core.colors import (          # noqa: F401  (re-exported on purpose)
    ANIMATED_STYLES,
    AURORA_PATHS,
    DEFAULT_STOPS,
    FLOW_SAMPLES,
    GLASS_DARK_BAND,
    GLASS_LIGHT_BAND,
    MAX_KEY_COLORS,
    ORBIT_X,
    ORBIT_Y,
    PLAIN_DARK_BAND,
    PLAIN_LIGHT_BAND,
    PULSE_MAX,
    PULSE_MIN,
    RADIAL_CENTER_X,
    SHIMMER_WIDTH,
    STYLE_CLOCK,
    WAVE_SWAY,
    _at_luminance,
    _blend,
    _lighten,
    _luminance,
    _sample,
    album_colors,
    arrange,
    cyclic_rgb,
    gradient_stops,
    parse_hex,
    random_shape,
    sub_rgb,
    to_hex,
)

# Pattern images are big — a wide lyric line at Retina scale is most of a
# megabyte — and since the phase moves every frame, yesterday's images are
# never asked for again. So this is a one-frame memo, not a cache: it exists
# only so the several lines sharing a frame draw one image between them, and
# the overlay empties it as soon as the phase moves on.
_gradient_cache = {}
_ns_ramp_cache = {}


def drop_gradient_cache():
    _gradient_cache.clear()


def sub_color(stops, dark_background, glass=False):
    """The quiet colour a sub-line is set in, as an NSColor."""
    return solid_color(sub_rgb(stops, dark_background, glass))


def cyclic_colors(stops, phase, samples=FLOW_SAMPLES):
    """The seamless ramp as NSColors, memoised.

    Every visible line asks for the same ramp at the same phase on the same
    frame, and building 49 NSColors each time was pure repetition. The
    tuples themselves are already memoised a layer down in `core.colors`.
    """
    key = (tuple(stops), round(phase, 5), samples)
    hit = _ns_ramp_cache.get(key)
    if hit is not None:
        return hit
    value = _ns_colors(cyclic_rgb(stops, phase, samples))
    if len(_ns_ramp_cache) > 64:
        _ns_ramp_cache.clear()
    _ns_ramp_cache[key] = value
    return value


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


def _ns_colors(stops):
    return [
        NSColor.colorWithCalibratedRed_green_blue_alpha_(*rgb, 1.0) for rgb in stops
    ]


def solid_color(rgb):
    return NSColor.colorWithCalibratedRed_green_blue_alpha_(*rgb, 1.0)
