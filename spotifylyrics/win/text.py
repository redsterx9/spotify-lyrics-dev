"""Measuring and laying out a line of lyrics for Qt.

The overlay draws its words as filled outlines rather than as label text,
because that is the only way a gradient can run *through* the glyphs. So
every question a text field would normally answer for us — how wide is
this, where do the wrapped lines break, what does an elided line look like
— has to be answered here.

Kept apart from the overlay so both it and the settings window's live
previews measure the same way. They have to: the window is sized from these
numbers and the glass pill is drawn around them, and a preview that
measured differently would show a pill that the real overlay never draws.
"""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QFont, QFontMetricsF, QPainterPath, QTextLayout

from ..core import geometry
from ..core.config import config

_metrics_cache = {}


def font(size, bold=False):
    """The face the lyrics are set in, at this size.

    A named family is honoured if the system has it; otherwise this falls
    back to whatever Qt considers the UI font, which on Windows is Segoe UI
    — the counterpart of the Mac's system font, and the right default for
    an app that is trying to look like it belongs.
    """
    family = config.get("font_family")
    result = QFont()
    if family:
        result.setFamily(family)
    else:
        result.setStyleHint(QFont.SansSerif)
        result.setFamily(QFont().defaultFamily())
    result.setPointSizeF(max(float(size), 1.0))
    # Medium rather than Bold, matching the Mac's NSFontWeightMedium: at
    # lyric sizes real bold is heavier than this design wants, and the
    # difference is what keeps a bold lyric from shouting over its own
    # translation.
    result.setWeight(QFont.Medium if bold else QFont.Normal)
    return result


def metrics(qfont):
    key = (qfont.family(), qfont.pointSizeF(), qfont.weight())
    hit = _metrics_cache.get(key)
    if hit is None:
        if len(_metrics_cache) > 64:
            _metrics_cache.clear()
        hit = QFontMetricsF(qfont)
        _metrics_cache[key] = hit
    return hit


def line_height(size, bold=False):
    """Row height for the font actually in use.

    Qt reports the descender as a positive distance below the baseline,
    which is the sign `core.geometry.line_height` wants; AppKit reports it
    negative and negates it at the call site. Same formula, same answer.
    """
    fm = metrics(font(size, bold))
    return geometry.line_height(fm.ascent(), fm.descent(), fm.leading(), size)


def advance(text, size, bold=False):
    """How wide this string is if nothing ever wrapped it."""
    if not text or not text.strip():
        return 0.0
    return metrics(font(size, bold)).horizontalAdvance(text)


def widest(texts, size, bold=False):
    if not texts:
        return 0.0
    return max((advance(t, size, bold) for t in texts if t and t.strip()),
               default=0.0)


def lay_out(text, qfont, max_width, max_lines, wrap):
    """Break `text` into the lines that will actually be drawn.

    Returns `[(line, x_offset, baseline_y, width)]` measured from the top
    left of the block, plus the block's own size. Everything downstream —
    the window width, the glass pill, the brightness sample — is measured
    from what this returns rather than from the string's raw advance, so a
    wrapped line is never mistaken for a very wide one.
    """
    if not text or not text.strip():
        return [], 0.0, 0.0

    fm = metrics(qfont)
    if not wrap or max_lines == 1:
        drawn = text
        width = fm.horizontalAdvance(drawn)
        if width > max_width and geometry.overflow_mode() == "truncate":
            # "Cut" ends the line with an ellipsis rather than letting it
            # run out of the window; the other one-line modes have already
            # grown the window to fit.
            drawn = fm.elidedText(text, Qt.ElideRight, max_width)
            width = fm.horizontalAdvance(drawn)
        return ([(drawn, 0.0, fm.ascent(), width)],
                width, fm.height())

    layout = QTextLayout(text, qfont)
    option = layout.textOption()
    option.setWrapMode(option.WrapMode.WrapAtWordBoundaryOrAnywhere)
    layout.setTextOption(option)

    layout.beginLayout()
    lines, widest_line, y = [], 0.0, 0.0
    limit = max_lines if max_lines > 0 else 1000
    while len(lines) < limit:
        line = layout.createLine()
        if not line.isValid():
            break
        line.setLineWidth(max_width)
        line.setPosition(line.position())
        start = line.textStart()
        piece = text[start:start + line.textLength()]
        width = line.naturalTextWidth()
        lines.append((piece.rstrip(), 0.0, y + fm.ascent(), width))
        widest_line = max(widest_line, width)
        y += fm.height()
    layout.endLayout()

    if not lines:
        return [], 0.0, 0.0
    return lines, widest_line, y


def measure(text, size, bold, max_width, max_lines=None):
    """Real drawn size of a line, wrapping included.

    The raw advance reports the width as if the text never wrapped, which
    makes a wrapped line look far wider than it is and would push the glass
    pill off the screen.
    """
    cap = geometry.max_lines() if max_lines is None else max_lines
    if cap <= 1:
        # Unclamped on purpose: the sliding mode needs to know how far the
        # words actually run. Callers that draw a box clamp it themselves.
        return advance(text, size, bold), line_height(size, bold)
    _lines, width, height = lay_out(
        text, font(size, bold), max_width, cap, True)
    import math
    return min(math.ceil(width), max_width), math.ceil(height) + 2


def add_to_path(path, text, qfont, box, align_right, max_lines, wrap):
    """Put `text` into `path` inside `box`, and say where the ink landed.

    The returned rectangle is the ink's own bounds rather than the box's:
    the glass pill is drawn around it, and a right-aligned line in a
    full-width box would otherwise get a pill spanning the whole window.
    """
    lines, widest_line, height = lay_out(
        text, qfont, box.width(), max_lines, wrap)
    if not lines:
        return None

    left = box.right() - widest_line if align_right else box.left()
    for piece, _dx, baseline, width in lines:
        x = box.right() - width if align_right else box.left()
        path.addText(x, box.top() + baseline, qfont, piece)
    return QRectF(left, box.top(), widest_line, height)
