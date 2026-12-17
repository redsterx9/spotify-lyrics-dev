"""The Windows answer to Liquid Glass: real system blur behind the pills.

macOS 26 gives the Mac build an `NSGlassEffectView` per lyric line. Windows
has its own version of the same idea and has had it longer — the acrylic
material behind the Start menu and the taskbar flyouts — reached through
`SetWindowCompositionAttribute`. Both are the compositor blurring what is
actually behind the window, which is the thing that makes glass read as
glass; a painted approximation of a blur cannot, because it has nothing to
blur.

The catch is that acrylic applies to a *window*, not to a shape inside one,
and this design puts a separate pane behind each line. So the blur lives on
a window of its own, sitting directly under the text, with its window
region set to the union of the pill shapes. DWM then blurs exactly those
rounded rectangles and nothing else.

Where that is not available — Windows 10 before 1803, or a machine with
transparency effects switched off in Settings, which is a preference and
must be respected — the pane falls back to the flat dark plate the Mac
already uses on bright desktops. It is the same fallback, reached for the
same reason: better an honest panel than a smear that is not glass.
"""

import ctypes
from ctypes import wintypes

from ..core import safety

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
_dwmapi = None
try:
    _dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
except OSError:                            # pragma: no cover
    pass

ACCENT_DISABLED = 0
ACCENT_ENABLE_BLURBEHIND = 3
ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
WCA_ACCENT_POLICY = 19

# Nothing about the tint here is arbitrary: it is the plate's own colour
# from `core.geometry`, so switching between real acrylic and the painted
# fallback changes how much you can see through the pane and nothing else.
DWMWA_USE_IMMERSIVE_DARK_MODE = 20


class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [("AccentState", ctypes.c_int),
                ("AccentFlags", ctypes.c_int),
                ("GradientColor", ctypes.c_uint),
                ("AnimationId", ctypes.c_int)]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [("Attribute", ctypes.c_int),
                ("Data", ctypes.c_void_p),
                ("SizeOfData", ctypes.c_size_t)]


_set_composition = None
_probed = False
_available = None


def _resolve():
    """Find SetWindowCompositionAttribute, which has no import library.

    It is exported by user32 but not declared in any public header, which
    is why it is looked up by name rather than called directly. That is
    also why every failure path here is silent-but-logged: this is a
    documented-by-observation API and the app has to work without it.
    """
    global _set_composition, _probed
    if _probed:
        return _set_composition
    _probed = True
    try:
        _set_composition = _user32.SetWindowCompositionAttribute
        _set_composition.argtypes = [
            wintypes.HWND, ctypes.POINTER(WINDOWCOMPOSITIONATTRIBDATA)]
        _set_composition.restype = wintypes.BOOL
    except AttributeError:
        safety.log("[유리 배경] 이 Windows 버전은 아크릴 흐림 효과를 "
                   "제공하지 않습니다. 진한 판으로 대신합니다.")
        _set_composition = None
    return _set_composition


def transparency_enabled():
    """Whether the user has left transparency effects switched on.

    Somebody who turned these off in Settings → Personalisation, or who is
    running with a reduced-motion or performance profile, has said they do
    not want blurred surfaces. Forcing acrylic on anyway would be ignoring
    a system preference; the plate is used instead, which is a material
    they did not switch off.
    """
    import winreg
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        ) as key:
            value, _ = winreg.QueryValueEx(key, "EnableTransparency")
            return bool(value)
    except OSError:
        # No value means the default, and the default is on.
        return True


def available():
    """Whether a real blurred pane can be had on this machine right now."""
    global _available
    if _available is None:
        _available = _resolve() is not None and transparency_enabled()
    return _available


def refresh_availability():
    """Re-ask, for when the user changes the setting while we are running."""
    global _available
    _available = None
    return available()


def apply_acrylic(hwnd, tint_rgba=0x40000000):
    """Turn one window into a pane of acrylic.

    `tint_rgba` is packed the way this API wants it, which is ABGR rather
    than the ARGB everything else in this app uses — the alpha byte is how
    opaque the tint is over the blur, and the three below it are the
    colour. Getting the order wrong is invisible against a grey desktop and
    completely wrong against a coloured one, which is exactly the bug this
    comment exists to prevent.
    """
    setter = _resolve()
    if setter is None or not hwnd:
        return False
    try:
        policy = ACCENT_POLICY()
        policy.AccentState = ACCENT_ENABLE_ACRYLICBLURBEHIND
        policy.AccentFlags = 2                # draw the tint on all edges
        policy.GradientColor = tint_rgba
        policy.AnimationId = 0

        data = WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute = WCA_ACCENT_POLICY
        data.Data = ctypes.cast(ctypes.pointer(policy), ctypes.c_void_p)
        data.SizeOfData = ctypes.sizeof(policy)
        return bool(setter(wintypes.HWND(hwnd), ctypes.byref(data)))
    except Exception as error:
        safety.log(f"[유리 배경] 아크릴을 적용하지 못했습니다: {error}")
        return False


def clear_acrylic(hwnd):
    setter = _resolve()
    if setter is None or not hwnd:
        return
    try:
        policy = ACCENT_POLICY()
        policy.AccentState = ACCENT_DISABLED
        data = WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute = WCA_ACCENT_POLICY
        data.Data = ctypes.cast(ctypes.pointer(policy), ctypes.c_void_p)
        data.SizeOfData = ctypes.sizeof(policy)
        setter(wintypes.HWND(hwnd), ctypes.byref(data))
    except Exception:
        pass


def set_pill_region(hwnd, pills, scale=1.0):
    """Confine a window to the union of the rounded rectangles in `pills`.

    This is what turns one blurred window into several blurred panes. Each
    pill arrives as (x, y, w, h, radius) in the window's own logical
    coordinates with a top-left origin; the region has to be in physical
    pixels, so everything is scaled on the way in — on a 150% display an
    unscaled region would cover two thirds of each pane and clip the rest.

    Passing no pills empties the region, which hides the window's blur
    entirely — the right answer between songs, when there is nothing for a
    pane to sit behind.
    """
    if not hwnd:
        return False
    try:
        combined = _gdi32.CreateRectRgn(0, 0, 0, 0)
        if not combined:
            return False
        for x, y, w, h, radius in pills:
            if w < 1 or h < 1:
                continue
            # The diameter, not the radius: CreateRoundRectRgn takes the
            # width and height of the ellipse it corners with.
            diameter = int(round(max(radius, 0) * 2 * scale))
            piece = _gdi32.CreateRoundRectRgn(
                int(round(x * scale)), int(round(y * scale)),
                int(round((x + w) * scale)) + 1,
                int(round((y + h) * scale)) + 1,
                diameter, diameter)
            if not piece:
                continue
            _gdi32.CombineRgn(combined, combined, piece, 2)   # RGN_OR
            _gdi32.DeleteObject(piece)
        # The window takes ownership of the region — it must not be deleted
        # here, and deleting it is a use-after-free that shows up as the
        # pane vanishing at random.
        return bool(_user32.SetWindowRgn(wintypes.HWND(hwnd), combined, True))
    except Exception as error:
        safety.log(f"[유리 배경] 창 영역을 설정하지 못했습니다: {error}")
        return False


def pack_tint(white, alpha):
    """The tint colour, in the byte order this one API expects.

    `white` is the plate's greyscale value and `alpha` how strongly it is
    laid over the blur, both 0..1 — the same two numbers the painted
    fallback uses, so the two materials are tuned together.
    """
    level = max(0, min(int(round(white * 255)), 255))
    opacity = max(0, min(int(round(alpha * 255)), 255))
    return (opacity << 24) | (level << 16) | (level << 8) | level
