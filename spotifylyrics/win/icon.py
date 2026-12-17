"""The app's mark, drawn rather than shipped as a file.

Two reasons it is code. A tray icon has to be legible at 16 pixels on both
a light and a dark taskbar, and Windows will not recolour a bitmap for you
the way macOS recolours a template image — so the icon is drawn in whatever
tone the current taskbar needs. And drawing it means every size is exact
rather than resampled, which at 16 and 20 pixels is the difference between
a note and a smudge.

The window and installer icon is a different thing and is a real .ico built
from this at package time; see `tools/make_win_icon.py`.
"""

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

TRAY_SIZES = (16, 20, 24, 32, 48, 64)


def _draw(size, colour, glyph="♪"):
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.TextAntialiasing, True)

    font = QFont()
    # Sized against the box rather than the point size: the glyph's ink is
    # about two thirds of its em, so asking for the full height gives a
    # note that overflows a 16px tray slot and gets clipped flat on top.
    font.setPixelSize(int(size * 0.86))
    painter.setFont(font)
    painter.setPen(colour)
    painter.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, glyph)
    painter.end()
    return pixmap


def tray_icon(dark_taskbar=True, warning=False):
    """The notification-area icon, in the tone this taskbar needs.

    `warning` swaps the note for a warning sign, which is the same signal
    the Mac gives by switching its status item's symbol — the one fault
    that stops this app dead has to be visible somewhere a person will
    look, and a line in a log file is not that.
    """
    colour = QColor(255, 255, 255) if dark_taskbar else QColor(0, 0, 0)
    glyph = "⚠" if warning else "♪"
    icon = QIcon()
    for size in TRAY_SIZES:
        icon.addPixmap(_draw(size, colour, glyph))
    return icon


def app_icon():
    """The icon for windows and the taskbar button.

    Full colour, because this one sits on a title bar and in Alt-Tab rather
    than in a monochrome tray, and a flat white note there looks like a
    missing asset.
    """
    icon = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing, True)
        radius = size * 0.22
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(26, 28, 34))
        painter.drawRoundedRect(QRectF(0, 0, size, size), radius, radius)
        font = QFont()
        font.setPixelSize(int(size * 0.66))
        painter.setFont(font)
        painter.setPen(QColor(0xF2, 0x8A, 0x6C))
        painter.drawText(QRectF(0, 0, size, size), Qt.AlignCenter, "♪")
        painter.end()
        icon.addPixmap(pixmap)
    return icon


def taskbar_is_dark():
    """Whether the taskbar is dark, so the tray glyph can contrast with it.

    Windows keeps the taskbar's theme apart from the app theme — plenty of
    people run light apps on a dark taskbar — so this reads the one that
    actually decides what is behind our icon. Absent, the default is dark,
    which has been the Windows default since 10.
    """
    import winreg
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        ) as key:
            value, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
            return not bool(value)
    except OSError:
        return True
