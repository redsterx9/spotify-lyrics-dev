"""The live samples under nearly every setting.

Almost every control in this window has a picture of its own effect
underneath it, and that is not decoration — it is how the window is
navigable by somebody who did not write it. Reading "줄바꿈" tells you less
than watching the line actually wrap, and no sentence distinguishes
"overshoots slightly" from "slides to a stop".

So these draw through exactly the same code the overlay does:
`core.colors` for the palette, `win.painting` for the gradient,
`win.text` for the measurement, `core.motion` for the movement. A preview
that approximated any of that would be a lie told confidently, which is
worse than no preview at all.
"""

import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QWidget

from ..core import colors, geometry, motion as motion_mod
from ..core.config import config
from ..core.ui_spec import (
    MOTION_BASE_SIZE,
    MOTION_ROW_ALPHA,
    MOTION_ROW_SCALE,
    MOTION_SAMPLE,
    MOTION_STEP,
    MOTION_TOP_PAD,
    DEMO_EDGE,
    DEMO_LINE_GAP,
    DEMO_PILL_PAD_X,
    DEMO_PILL_PAD_Y,
)
from . import painting, text as text_mod

# A calm three-tone ramp. Primary red/green/blue reads as a test pattern
# rather than as something you would want your lyrics painted in.
PREVIEW_STOPS = [(0.98, 0.62, 0.42), (0.94, 0.44, 0.55), (0.55, 0.45, 0.88)]
SWATCH_W, SWATCH_H = 46, 13
PREVIEW_FPS = 20


def gradient_swatch(style, phase=0.0, width=None, height=None,
                    ratio=1.0):
    """A strip drawn exactly the way that style paints lyrics.

    Sized by the caller: the settings rows have room for a small chip and
    the tour has room for a proper band. A shape like 오로라 or 물결 needs the
    width to be recognisable at all — at 46pt every one of them is the same
    smear of pink, which is what made the list unusable before the strip
    was widened.
    """
    width = int(width or SWATCH_W)
    height = int(height or SWATCH_H)
    pixmap = QPixmap(int(width * ratio), int(height * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    box = QRectF(0, 0, width, height)
    path = QPainterPath()
    path.addRoundedRect(box, height / 2, height / 2)
    painter.setClipPath(path)
    if style == "solid":
        painter.fillRect(box, painting.solid_color(PREVIEW_STOPS[0]))
    else:
        painter.fillRect(box, painting.gradient_brush(
            box, PREVIEW_STOPS, angle=0.0, style=style, phase=phase))
    painter.end()
    return pixmap


class DemoRow(QWidget):
    """One or more sample lyric lines, drawn as the overlay would draw them.

    `lines` is a list of (text, size, alpha) — or (text, scale, alpha) for
    credits, which follow the translation size the way the real credit roll
    does rather than carrying a size of their own.
    """

    def __init__(self, lines, row_h, follow_overflow=False, credit=False,
                 group=False, parent=None):
        super().__init__(parent)
        self.lines = list(lines)
        self.follow_overflow = follow_overflow
        self.credit = credit
        self.group = group
        self.phase = 0.0
        self.setFixedHeight(int(row_h * (len(lines) if not group else 1)))
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def set_lines(self, lines):
        self.lines = list(lines)
        self.update()

    def refresh(self, phase):
        self.phase = phase
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        try:
            self._paint(painter)
        finally:
            painter.end()

    def _paint(self, painter):
        from .widgets import is_dark
        dark = is_dark(self)
        glassed = bool(config.get("glass"))
        stops = colors.gradient_stops(
            dark, config.get("gradient_source"), config.get("custom_color"),
            None, glass=glassed)
        shape = geometry.gradient_shape(None)
        align_right = geometry.aligns_right()

        room = self.width() - 2 * DEMO_EDGE
        y = 0.0
        rows = [self.lines] if self.group else [[line] for line in self.lines]
        height_each = self.height() / max(len(rows), 1)

        for group in rows:
            block_top = y
            path = QPainterPath()
            sub = QPainterPath()
            box_left = box_right = None
            inner_y = y + 6

            for index, (text, size, alpha) in enumerate(group):
                if not text or not text.strip():
                    inner_y += text_mod.line_height(
                        config.get("sub_font_size")) + DEMO_LINE_GAP
                    continue
                points = self._size_of(size)
                bold = config.get("font_bold") and index == 0 and not self.credit
                qfont = text_mod.font(points, bold)
                line_h = text_mod.line_height(points, bold)
                target = path if index == 0 else sub
                box = QRectF(DEMO_EDGE, inner_y, room, line_h)
                mark = text_mod.add_to_path(
                    target, text, qfont, box, align_right,
                    self._max_lines(), self._wraps())
                if mark is not None:
                    box_left = (mark.left() if box_left is None
                                else min(box_left, mark.left()))
                    box_right = (mark.right() if box_right is None
                                 else max(box_right, mark.right()))
                inner_y += line_h + DEMO_LINE_GAP

            if box_left is not None:
                if glassed:
                    self._draw_pill(painter, box_left, box_right,
                                    block_top + 2, inner_y - block_top - 4)
                first_alpha = group[0][2] if group else 1.0
                painter.setOpacity(first_alpha)
                if config.get("text_gradient") and not self.credit:
                    brush = painting.gradient_brush(
                        path.boundingRect(), painting.arrange(stops, shape),
                        angle=shape["angle"], style=shape["style"],
                        phase=self.phase)
                else:
                    brush = painting.solid_color(stops[0])
                painter.fillPath(path, brush)
                if not sub.isEmpty():
                    painter.setOpacity(first_alpha * 0.85)
                    painter.fillPath(
                        sub, painting.sub_color(stops, dark, glass=glassed))
                painter.setOpacity(1.0)
            y += height_each

    def _size_of(self, size):
        """A credit's number is a scale on the sub size; everything else is pt."""
        if self.credit:
            return max(round(config.get("sub_font_size") * size), 8)
        return size

    def _max_lines(self):
        if self.credit:
            return 0
        if not self.follow_overflow:
            return 1
        return geometry.max_lines()

    def _wraps(self):
        if self.credit:
            return True
        return self.follow_overflow and geometry.overflow_mode() == "wrap"

    def _draw_pill(self, painter, left, right, top, height):
        """The pane, drawn the way the overlay draws its plate.

        A preview cannot have real acrylic behind it — there is a settings
        window there, not a desktop — so it always shows the plate. Said
        here rather than hidden, because it is the one place a preview is
        knowingly not identical to the thing it previews.
        """
        radius = geometry.corner_radius(height)
        from .widgets import is_dark
        dark = is_dark(self)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255, 34) if dark
                         else QColor(0, 0, 0, 26))
        painter.drawRoundedRect(
            QRectF(left - DEMO_PILL_PAD_X, top - DEMO_PILL_PAD_Y,
                   (right - left) + 2 * DEMO_PILL_PAD_X,
                   height + 2 * DEMO_PILL_PAD_Y),
            radius, radius)


class MotionDemo(QWidget):
    """A stack of lyrics that really scrolls, on the real animation.

    The presets differ in ways no sentence captures — "slides to a stop"
    and "overshoots slightly" read the same on paper — so the tab shows the
    movement instead of naming it. The curve comes from `core.motion`, the
    same function the overlay animates on, so what plays here is not a
    demonstration of the setting: it is the setting.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(int(MOTION_TOP_PAD + 3 * MOTION_STEP + 12))
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.index = 0
        self._curve = None
        self._started = 0.0
        self._offset = 0.0
        self._frame = QTimer(self)
        self._frame.timeout.connect(self._advance)

    def step(self):
        """Move on one line, the way the overlay does when a lyric changes."""
        self.index = (self.index + 1) % len(MOTION_SAMPLE)
        if not config.get("animate"):
            self._offset = 0.0
            self.update()
            return
        self._curve = motion_mod.path(MOTION_STEP, fps=60.0)
        self._started = time.monotonic()
        self._offset = self._curve[0] if self._curve else 0.0
        if not self._frame.isActive():
            self._frame.start(16)
        self.update()

    def stop(self):
        self._frame.stop()

    def _advance(self):
        if not self._curve:
            self._frame.stop()
            return
        frame = int((time.monotonic() - self._started) * 60.0)
        if frame >= len(self._curve) - 1:
            self._offset = 0.0
            self._curve = None
            self._frame.stop()
        else:
            self._offset = self._curve[frame]
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        from .widgets import is_dark
        dark = is_dark(self)
        stops = colors.gradient_stops(
            dark, config.get("gradient_source"), config.get("custom_color"),
            None, glass=False)
        align_right = geometry.aligns_right()
        room = self.width() - 2 * DEMO_EDGE

        painter.setClipRect(self.rect())
        for slot in range(len(MOTION_ROW_ALPHA)):
            alpha = MOTION_ROW_ALPHA[slot]
            if alpha <= 0.0:
                continue
            text = MOTION_SAMPLE[(self.index + slot) % len(MOTION_SAMPLE)]
            size = max(round(MOTION_BASE_SIZE * MOTION_ROW_SCALE[slot]), 8)
            qfont = text_mod.font(size, False)
            line_h = text_mod.line_height(size, False)
            y = MOTION_TOP_PAD + slot * MOTION_STEP - self._offset
            path = QPainterPath()
            text_mod.add_to_path(path, text, qfont,
                                 QRectF(DEMO_EDGE, y, room, line_h),
                                 align_right, 1, False)
            painter.setOpacity(alpha)
            painter.fillPath(path, painting.solid_color(stops[0]))
        painter.setOpacity(1.0)
        painter.end()
