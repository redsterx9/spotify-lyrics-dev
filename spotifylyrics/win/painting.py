"""Turning the shared colour maths into something Qt can fill glyphs with.

The counterpart of `mac/palette.py`, and deliberately the same shape: the
arithmetic — which colours, at what brightness, in what order — lives in
`core.colors` and is identical on both systems. What is here is the part
that is not: a QColor per stop, a gradient per style, and the eleven
branches that lay them out.

Those eleven branches are a translation, not a reimplementation. Each one
below is the same construction as the AppKit branch it mirrors, in the same
order, with the same constants, so a song that draws a slow lavender
shimmer on a Mac draws a slow lavender shimmer here. Where the two toolkits
genuinely disagree — Qt's y axis runs down, AppKit's runs up — the
difference is absorbed here and nowhere else, so no caller has to hold two
coordinate systems in mind.

Most styles come back as a live gradient rather than a rasterised image.
AppKit needed a pattern image because an NSColor is the only thing a text
attribute will take; Qt fills a QPainterPath with a QBrush directly, which
is both sharper and considerably cheaper. Only the styles that stack
several passes — the drifting blobs and the sweeping highlight — are
rendered to an image first, because they genuinely are composites.
"""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QConicalGradient,
    QImage,
    QLinearGradient,
    QPainter,
    QRadialGradient,
)

from ..core.colors import (          # noqa: F401  (re-exported on purpose)
    ANIMATED_STYLES,
    AURORA_PATHS,
    DEFAULT_STOPS,
    FLOW_SAMPLES,
    MAX_KEY_COLORS,
    ORBIT_X,
    ORBIT_Y,
    PULSE_MAX,
    PULSE_MIN,
    RADIAL_CENTER_X,
    SHIMMER_WIDTH,
    STYLE_CLOCK,
    WAVE_SWAY,
    _blend,
    _lighten,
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

# Composite styles are rasterised; this holds one frame of them, exactly as
# the Mac's pattern-image memo does. The phase moves every frame, so
# yesterday's images are never asked for again — it exists only so the
# several lines sharing a frame draw one image between them.
_image_cache = {}

COMPOSITE_STYLES = ("aurora", "shimmer")


def drop_gradient_cache():
    _image_cache.clear()


def qcolor(rgb, alpha=1.0):
    """A QColor from a (r, g, b) triple of floats in 0..1."""
    return QColor.fromRgbF(
        max(0.0, min(rgb[0], 1.0)),
        max(0.0, min(rgb[1], 1.0)),
        max(0.0, min(rgb[2], 1.0)),
        max(0.0, min(alpha, 1.0)),
    )


def solid_color(rgb):
    return qcolor(rgb)


def sub_color(stops, dark_background, glass=False):
    """The quiet colour a sub-line is set in, as a QColor."""
    return qcolor(sub_rgb(stops, dark_background, glass))


def _spread(gradient, stops):
    """Space the colours evenly along the ramp.

    `NSGradient.initWithColors_` does this implicitly and it is what nine of
    the eleven styles want; Qt asks for each position, so it is said out
    loud here once rather than in every branch.
    """
    count = len(stops)
    if count == 1:
        gradient.setColorAt(0.0, qcolor(stops[0]))
        gradient.setColorAt(1.0, qcolor(stops[0]))
        return gradient
    for i, rgb in enumerate(stops):
        gradient.setColorAt(i / (count - 1), qcolor(rgb))
    return gradient


def _axis(rect, angle):
    """Start and end points for a gradient running across `rect` at `angle`.

    This is what `NSGradient.drawInRect_angle_` does for us on the Mac: the
    line passes through the centre, and it is long enough that the ramp
    covers the whole rectangle rather than leaving flat colour in the
    corners. The projection of a w×h box onto a direction is
    |w·cos| + |h·sin|, which is the length used.

    The sine is negated because Qt's y axis points down. Without that, an
    angle of 90° would run top-to-bottom here and bottom-to-top on the Mac,
    and every angled style would be a mirror image of itself.
    """
    radians = math.radians(angle)
    dx, dy = math.cos(radians), -math.sin(radians)
    length = abs(rect.width() * dx) + abs(rect.height() * dy)
    cx, cy = rect.center().x(), rect.center().y()
    half = length / 2.0
    return (QPointF(cx - dx * half, cy - dy * half),
            QPointF(cx + dx * half, cy + dy * half))


def _radial(rect, rel_x, rel_y):
    """A radial gradient centred where AppKit's relative position puts it.

    `relativeCenterPosition` runs -1..1 across the rectangle with 0,0 at the
    middle. The radius is the distance to the furthest corner, which is what
    makes the ramp fill the rectangle rather than stop inside it.
    """
    cx = rect.center().x() + rel_x * rect.width() / 2.0
    # Negated for the same reason as the axis: positive y is up on the Mac.
    cy = rect.center().y() - rel_y * rect.height() / 2.0
    corners = [
        (rect.left(), rect.top()), (rect.right(), rect.top()),
        (rect.left(), rect.bottom()), (rect.right(), rect.bottom()),
    ]
    radius = max(math.hypot(x - cx, y - cy) for x, y in corners)
    return QRadialGradient(QPointF(cx, cy), max(radius, 1.0))


def gradient_brush(rect, stops, angle=0.0, style="linear", phase=0.0):
    """A brush that paints text with this style's gradient.

    `rect` is where the words actually sit, in the painter's own
    coordinates, so the ramp runs across the line rather than tiling
    inside it — the same thing the Mac achieves by phasing a pattern image
    onto the field's origin.
    """
    if not stops:
        return QBrush(QColor(255, 255, 255))
    if len(stops) < 2:
        return QBrush(qcolor(stops[0]))

    rect = QRectF(rect)
    if rect.width() < 1 or rect.height() < 1:
        return QBrush(qcolor(stops[0]))

    if style in COMPOSITE_STYLES:
        return _composite_brush(rect, stops, angle, style, phase)

    if style == "radial":
        return QBrush(_spread(_radial(rect, RADIAL_CENTER_X * 2 - 1, 0.0),
                              stops))

    if style == "flow":
        # Sample a closed loop of the palette at the current phase. Drawing
        # an oversized gradient and sliding it instead leaves flat stretches
        # where the ramp runs off the edge, which reads as standing still.
        start, end = _axis(rect, angle)
        return QBrush(_spread(QLinearGradient(start, end),
                              cyclic_rgb(stops, phase)))

    if style == "spin":
        # The colours hold still and the axis turns instead. Reads as the
        # light moving around the words rather than through them.
        start, end = _axis(rect, angle + phase * 360.0)
        return QBrush(_spread(QLinearGradient(start, end), stops))

    if style == "wave":
        # The ramp slides while the whole gradient leans side to side, like
        # light through water. Both parts run exactly one cycle per phase —
        # at half a cycle the colours were mid-slide when the phase wrapped,
        # and the whole line jumped.
        turn = phase * 2.0 * math.pi
        start, end = _axis(rect, angle + WAVE_SWAY * math.sin(turn))
        return QBrush(_spread(QLinearGradient(start, end),
                              cyclic_rgb(stops, phase)))

    if style == "breathe":
        # The palette drifts toward its own average and blooms back apart —
        # the colours inhale together and exhale into place.
        mean = tuple(sum(c[i] for c in stops) / len(stops) for i in range(3))
        breath = 0.5 - 0.5 * math.cos(phase * 2.0 * math.pi)
        blended = [
            tuple(c[i] + (mean[i] - c[i]) * breath * 0.85 for i in range(3))
            for c in stops
        ]
        start, end = _axis(rect, angle)
        return QBrush(_spread(QLinearGradient(start, end), blended))

    if style == "pulse":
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
        gradient = _radial(rect, 0.0, 0.0)
        gradient.setColorAt(0.0, qcolor(core))
        gradient.setColorAt(mid, qcolor(_blend(core, edge, 0.5)))
        gradient.setColorAt(1.0, qcolor(edge))
        return QBrush(gradient)

    if style == "orbit":
        # One soft blob of colour travelling a slow ellipse under the text —
        # the closest of these to the drifting mesh YouTube Music uses.
        turn = phase * 2.0 * math.pi
        return QBrush(_spread(
            _radial(rect, ORBIT_X * math.cos(turn), ORBIT_Y * math.sin(turn)),
            stops))

    start, end = _axis(rect, angle)
    return QBrush(_spread(QLinearGradient(start, end), stops))


def _composite_brush(rect, stops, angle, style, phase):
    """The two styles that are genuinely several passes stacked.

    Rendered to an image and handed back as a texture brush, positioned so
    the image's corner lands on the text's corner. Everything else in this
    file avoids the image entirely, which is most of why the animated
    styles cost less here than they do on the Mac.
    """
    width = max(int(round(rect.width())), 1)
    height = max(int(round(rect.height())), 1)
    key = (width, height, round(angle, 1), style, round(phase, 3),
           tuple(round(c, 3) for rgb in stops for c in rgb))
    image = _image_cache.get(key)

    if image is None:
        image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing, True)
        box = QRectF(0, 0, width, height)

        if style == "aurora":
            # The YouTube Music look: soft blobs of the palette drifting
            # over the darkest colour, each on its own slow Lissajous path.
            base = min(stops, key=sum)
            painter.fillRect(box, qcolor(base))
            turn = phase * 2.0 * math.pi
            for i, stop in enumerate(c for c in stops if c is not base):
                fx, fy, off = AURORA_PATHS[i % len(AURORA_PATHS)]
                cx = 0.5 + 0.42 * math.sin(turn * fx + off)
                cy = 0.4 * math.sin(turn * fy + off * 1.7)
                blob = _radial(box, cx * 2.0 - 1.0, cy)
                blob.setColorAt(0.0, qcolor(stop, 0.95))
                blob.setColorAt(1.0, qcolor(stop, 0.0))
                painter.fillRect(box, QBrush(blob))
        else:
            # shimmer — the palette holds still; a soft band of its own
            # light sweeps across, the way polished UI text catches a
            # passing lamp.
            start, end = _axis(box, angle)
            painter.fillRect(box, QBrush(_spread(
                QLinearGradient(start, end), stops)))
            centre = (phase * (1.0 + 2 * SHIMMER_WIDTH)) - SHIMMER_WIDTH
            glow = _lighten(_sample(list(stops) + [stops[0]],
                                    max(0.0, min(centre, 1.0))))
            lo = max(0.0, centre - SHIMMER_WIDTH)
            hi = min(1.0, centre + SHIMMER_WIDTH)
            if hi - lo > 0.01:
                band = QLinearGradient(start, end)
                band.setColorAt(lo, qcolor(glow, 0.0))
                band.setColorAt(max(lo, min(centre, hi)), qcolor(glow, 0.65))
                band.setColorAt(hi, qcolor(glow, 0.0))
                painter.fillRect(box, QBrush(band))

        painter.end()
        if len(_image_cache) > 32:
            _image_cache.clear()
        _image_cache[key] = image

    brush = QBrush(image)
    # A texture brush tiles from the painter's origin, so without this the
    # ramp restarts partway through the first word — the same bug the Mac
    # fixes by setting the pattern phase to the field's own corner.
    from PySide6.QtGui import QTransform
    brush.setTransform(QTransform.fromTranslate(rect.left(), rect.top()))
    return brush
