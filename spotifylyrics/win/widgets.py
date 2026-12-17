"""The handful of controls Qt does not ship, drawn to match Windows 11.

Three things and no more. Everything else in the settings window is a real
Windows control — a QCheckBox, a QComboBox, a QSlider — drawn through the
system theme, because a settings window that reinvents its own checkbox is
a settings window that looks wrong on every machine but the author's.

What is here exists because the Mac build uses it and Qt has no equivalent:

  ToggleSwitch   the Mac's NSSwitch. Windows 11's own Settings app uses a
                 toggle for exactly these on/off choices, so this is not
                 importing a Mac idiom — it is the current native one, and
                 Qt simply has not caught up.
  Card           a rounded panel that groups related rows. The Mac window
                 is built out of these and so is Windows 11 Settings.
  ColorWell      a swatch that opens the system colour picker.
"""

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, Property, Signal
from PySide6.QtGui import QColor, QPainter, QPalette
from PySide6.QtWidgets import (
    QAbstractButton,
    QColorDialog,
    QFrame,
    QPushButton,
    QSizePolicy,
    QWidget,
)

TOGGLE_W, TOGGLE_H = 40, 22
KNOB_MARGIN = 3


def is_dark(widget):
    """Whether we are being drawn on a dark surface.

    Asked of the palette rather than of the registry: Qt already resolves
    the app's light/dark mode, and a widget inside a dialog with its own
    palette should follow that dialog rather than the desktop.
    """
    colour = widget.palette().color(QPalette.Window)
    return colour.lightnessF() < 0.5


class ToggleSwitch(QAbstractButton):
    """An on/off switch, animated, and reachable from the keyboard.

    Focus and Space are handled by QAbstractButton, which is the whole
    reason this subclasses it rather than QWidget: a control somebody
    cannot Tab to is a control somebody cannot use, and on Windows the
    focus rectangle is not a nicety.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(TOGGLE_W, TOGGLE_H)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.StrongFocus)
        self._travel = 0.0
        self._slide = QPropertyAnimation(self, b"travel", self)
        self._slide.setDuration(140)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self._on_toggled)

    def _on_toggled(self, on):
        self._slide.stop()
        self._slide.setStartValue(self._travel)
        self._slide.setEndValue(1.0 if on else 0.0)
        self._slide.start()

    def setChecked(self, on):
        super().setChecked(on)
        # Set outright as well as animated, so a switch that is built in the
        # "on" position does not slide across on first paint.
        if not self._slide.state():
            self._travel = 1.0 if on else 0.0
            self.update()

    def get_travel(self):
        return self._travel

    def set_travel(self, value):
        self._travel = value
        self.update()

    travel = Property(float, get_travel, set_travel)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        dark = is_dark(self)
        radius = self.height() / 2

        accent = self.palette().color(QPalette.Highlight)
        off = QColor(60, 60, 62) if dark else QColor(220, 220, 224)
        track = accent if self.isChecked() else off
        if not self.isEnabled():
            track.setAlphaF(0.4)
        painter.setPen(Qt.NoPen)
        painter.setBrush(track)
        painter.drawRoundedRect(QRectF(self.rect()), radius, radius)

        if self.hasFocus():
            # Windows draws a ring around the focused control rather than a
            # dotted rectangle inside it; matching that is what makes
            # keyboard navigation feel native rather than ported.
            ring = QColor(255, 255, 255) if dark else QColor(0, 0, 0)
            ring.setAlphaF(0.6)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(ring)
            painter.drawRoundedRect(
                QRectF(self.rect()).adjusted(1, 1, -1, -1), radius, radius)

        knob_d = self.height() - 2 * KNOB_MARGIN
        span = self.width() - knob_d - 2 * KNOB_MARGIN
        x = KNOB_MARGIN + span * self._travel
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(255, 255, 255) if self.isChecked() or not dark
                         else QColor(200, 200, 206))
        painter.drawEllipse(QRectF(x, KNOB_MARGIN, knob_d, knob_d))
        painter.end()


class Card(QFrame):
    """A rounded panel grouping related rows.

    The Mac window is built out of these and so is Windows 11's own
    Settings, so this is one of the places where keeping the Mac's shape
    and looking native are the same decision.
    """

    RADIUS = 8

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        dark = is_dark(self)
        fill = QColor(255, 255, 255, 14) if dark else QColor(255, 255, 255, 190)
        edge = QColor(255, 255, 255, 26) if dark else QColor(0, 0, 0, 20)
        painter.setBrush(fill)
        painter.setPen(edge)
        painter.drawRoundedRect(
            QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5),
            self.RADIUS, self.RADIUS)
        painter.end()


class ColorWell(QPushButton):
    """A swatch that opens the system colour picker."""

    colorPicked = Signal(str)

    def __init__(self, hex_value, parent=None):
        super().__init__(parent)
        self.setFixedSize(56, 24)
        self.setCursor(Qt.PointingHandCursor)
        self._hex = hex_value or "#FFFFFF"
        self.clicked.connect(self._choose)

    def hex_value(self):
        return self._hex

    def set_hex(self, value):
        self._hex = value or "#FFFFFF"
        self.update()

    def _choose(self):
        chosen = QColorDialog.getColor(
            QColor(self._hex), self, "",
            QColorDialog.DontUseNativeDialog if False else
            QColorDialog.ColorDialogOptions())
        if chosen.isValid():
            self.set_hex(chosen.name().upper())
            self.colorPicked.emit(self._hex)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        box = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.setBrush(QColor(self._hex))
        painter.setPen(QColor(0, 0, 0, 60) if not is_dark(self)
                       else QColor(255, 255, 255, 60))
        painter.drawRoundedRect(box, 4, 4)
        if self.hasFocus():
            ring = QColor(255, 255, 255) if is_dark(self) else QColor(0, 0, 0)
            ring.setAlphaF(0.7)
            painter.setBrush(Qt.NoBrush)
            painter.setPen(ring)
            painter.drawRoundedRect(box.adjusted(-1.5, -1.5, 1.5, 1.5), 6, 6)
        painter.end()


class Separator(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(1)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(),
                         QColor(255, 255, 255, 20) if is_dark(self)
                         else QColor(0, 0, 0, 18))
        painter.end()
