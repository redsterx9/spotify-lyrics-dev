"""Reads how bright the screen is directly behind each lyric line.

Split into a caller-thread half that reads window geometry and a worker
half that grabs pixels, because reading pixels is far too slow to sit in
the render tick. That division is the interface, not an implementation
detail — the Mac backend is built the same way for the same reason.

macOS needs a permission for this and can be refused it; Windows does not
ask, so `can_capture` here is about whether the call actually works rather
than about whether somebody said yes. What Windows needs instead is a way
to *not* photograph ourselves: `SetWindowDisplayAffinity` with
WDA_EXCLUDEFROMCAPTURE takes our own windows out of the composited desktop
image, which is the equivalent of the Mac's "everything below this window"
capture option. Without it the sampler reads the lyrics it just drew,
decides the backdrop is bright because the words are, flips them dark,
decides the backdrop is dark, and oscillates once a frame.
"""

import ctypes
from ctypes import wintypes

from ..core import safety

# A photo behind the words is not one brightness. Ten samples per line were
# enough for a plain desktop and far too few for album art, where a bright
# patch under half the line averaged away. The capture is the cost here, not
# the pixels, so the grid can be generous.
GRID_X = 11
GRID_Y = 3

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
DIB_RGB_COLORS = 0
BI_RGB = 0

WDA_NONE = 0x0
WDA_EXCLUDEFROMCAPTURE = 0x11

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

_can_capture = None
_excluded = set()


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER),
                ("bmiColors", wintypes.DWORD * 3)]


def exclude_from_capture(hwnd):
    """Take one of our own windows out of the desktop image we sample.

    Called for the overlay and for its glass backdrop. It also, usefully,
    keeps the lyrics out of anybody's screen share — which is a reasonable
    thing for an overlay that sits on top of everything to do, though it is
    not why it is here.

    Windows 10 2004 and later. On older builds the call fails harmlessly
    and the sampler falls back to reading the desktop with us in it; the
    words stay legible because the hysteresis in `core.geometry` will not
    let a row flap, but the adaptation is less exact. Saying so in the log
    beats silently sampling ourselves.
    """
    if not hwnd or hwnd in _excluded:
        return
    try:
        ok = _user32.SetWindowDisplayAffinity(
            wintypes.HWND(hwnd), wintypes.DWORD(WDA_EXCLUDEFROMCAPTURE))
        if ok:
            _excluded.add(hwnd)
        else:
            safety.log("[배경 밝기] 이 Windows 버전은 창을 캡처에서 "
                       "제외하지 못합니다 (Windows 10 2004 이상 필요). "
                       "밝기 판정이 조금 둔해집니다.")
    except Exception as error:
        safety.log(f"[배경 밝기] 캡처 제외 실패: {error}")


def can_capture():
    """Whether reading the screen actually works here.

    There is no permission to preflight, so this is a real attempt at a
    one-pixel grab rather than a question to the system. Cached: the answer
    does not change within a run, and the settings window asks on every
    rebuild.
    """
    global _can_capture
    if _can_capture is not None:
        return _can_capture
    try:
        _can_capture = _grab(0, 0, 1, 1) is not None
    except Exception:
        _can_capture = False
    return _can_capture


def request_capture():
    """Nothing to request; report whether it works.

    macOS shows a system prompt here and the settings window offers a
    button for it. Windows has no such prompt, so the button is left out
    entirely rather than offered and made to do nothing.
    """
    return can_capture()


def request_for(window):
    """Capture parameters for `window`. Read on the thread that owns it.

    `window` is the platform window object — on Windows a QWidget — and
    what comes back is in *physical* pixels, because that is what BitBlt
    deals in and what the sampling grid has to land on. A 1.5x display
    would otherwise be sampled at two thirds of the window's real area,
    with the bottom-right of every line never looked at.
    """
    try:
        handle = window.windowHandle()
        ratio = float(handle.devicePixelRatio()) if handle else 1.0
        geo = window.frameGeometry()
        if geo.width() < 1 or geo.height() < 1:
            return None
        return {
            "x": int(round(geo.x() * ratio)),
            "y": int(round(geo.y() * ratio)),
            "w": max(int(round(geo.width() * ratio)), 1),
            "h": max(int(round(geo.height() * ratio)), 1),
            "scale": ratio,
        }
    except Exception:
        return None


def sample(request, rects):
    """Average brightness (0..1) under each window-local, bottom-left rect.

    `rects` arrive in the overlay's own coordinates, bottom-left origin, in
    logical points — the same convention the Mac backend takes, so the
    overlay hands both backends the identical list.
    """
    if request is None:
        return None

    grabbed = _grab(request["x"], request["y"], request["w"], request["h"])
    if grabbed is None:
        return None
    pixels, width, height = grabbed

    scale = request.get("scale", 1.0)
    frame_h = request["h"] / scale if scale else request["h"]
    return [
        _luminance(pixels, width, height, rect, scale, frame_h)
        for rect in rects
    ]


def _grab(x, y, width, height):
    """The desktop under that rectangle, as top-down BGRA bytes.

    Every handle is released on the way out, including on the error paths.
    A GDI leak in a process that samples the screen twice a second is a
    process that stops being able to draw after a few hours.
    """
    screen_dc = memory_dc = bitmap = old = None
    try:
        screen_dc = _user32.GetDC(None)
        if not screen_dc:
            return None
        memory_dc = _gdi32.CreateCompatibleDC(screen_dc)
        if not memory_dc:
            return None

        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        # Negative height asks for a top-down bitmap, which is the order
        # the sampling loop below indexes in. Positive would hand back the
        # rows upside down and every brightness would be read from the
        # wrong end of the window.
        info.bmiHeader.biHeight = -height
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = BI_RGB

        bits = ctypes.c_void_p()
        bitmap = _gdi32.CreateDIBSection(
            memory_dc, ctypes.byref(info), DIB_RGB_COLORS,
            ctypes.byref(bits), None, 0)
        if not bitmap or not bits:
            return None
        old = _gdi32.SelectObject(memory_dc, bitmap)

        # CAPTUREBLT includes layered windows — other people's overlays,
        # which are exactly the bright things a lyric can end up sitting on
        # top of. Ours are excluded by display affinity instead.
        if not _gdi32.BitBlt(memory_dc, 0, 0, width, height,
                             screen_dc, x, y, SRCCOPY | CAPTUREBLT):
            return None

        size = width * height * 4
        return (ctypes.string_at(bits, size), width, height)
    except Exception as error:
        safety.log(f"[배경 밝기] 화면을 읽지 못했습니다: {error}")
        return None
    finally:
        if memory_dc and old:
            _gdi32.SelectObject(memory_dc, old)
        if bitmap:
            _gdi32.DeleteObject(bitmap)
        if memory_dc:
            _gdi32.DeleteDC(memory_dc)
        if screen_dc:
            _user32.ReleaseDC(None, screen_dc)


def _luminance(pixels, width, height, rect, scale, frame_h):
    """Mean brightness under one rect, on the same grid the Mac uses."""
    if rect is None:
        return None
    rx, ry, rw, rh = rect
    if rw < 1 or rh < 1:
        return None

    left = rx * scale
    # The rects are bottom-left based and the bitmap is top-down, so the
    # row has to be flipped through the window's height before it is scaled.
    top = (frame_h - ry - rh) * scale
    box_w = rw * scale
    box_h = rh * scale

    total = 0.0
    samples = 0
    for col in range(GRID_X):
        px = int(left + (col + 0.5) * box_w / GRID_X)
        if not 0 <= px < width:
            continue
        for row in range(GRID_Y):
            py = int(top + (row + 0.5) * box_h / GRID_Y)
            if not 0 <= py < height:
                continue
            at = (py * width + px) * 4
            # A DIB section is BGRA, so the channels are read in that order
            # and weighted the way Rec. 709 weights them. Reading it as
            # RGBA is invisible on a grey desktop and completely wrong on a
            # coloured one.
            total += (
                0.0722 * pixels[at]
                + 0.7152 * pixels[at + 1]
                + 0.2126 * pixels[at + 2]
            ) / 255.0
            samples += 1

    return total / samples if samples else None
