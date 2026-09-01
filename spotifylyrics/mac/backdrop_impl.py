"""Reads how bright the screen is directly behind each lyric line, on a Mac.

Split into a main-thread half that reads window geometry and a worker half
that grabs pixels, because reading pixels is far too slow to sit in the
render tick.
"""

import Quartz

# A photo behind the words is not one brightness. Ten samples per line were
# enough for a plain desktop and far too few for album art, where a bright
# patch under half the line averaged away. The capture is the cost here, not
# the pixels, so the grid can be generous.
GRID_X = 11
GRID_Y = 3



def can_capture():
    """Whether macOS will let us read the pixels behind the overlay.

    Without this the only symptom of a refused screen-recording permission
    was unreadable text: `sample` returns None, the per-line flags stay at
    their "assume a dark desktop" default, and pale lyrics get drawn onto a
    white window. Asking outright lets the app say so instead.
    """
    try:
        return bool(Quartz.CGPreflightScreenCaptureAccess())
    except AttributeError:      # pragma: no cover - very old macOS
        return True


def request_capture():
    """Ask for the permission, which shows the system's own prompt once."""
    try:
        return bool(Quartz.CGRequestScreenCaptureAccess())
    except AttributeError:      # pragma: no cover
        return False


def request_for(window):
    """Capture parameters for `window`. Must run on the main thread."""
    frame = window.frame()
    screen = window.screen()
    if screen is None or frame.size.width < 1 or frame.size.height < 1:
        return None

    # Quartz measures from the top-left of the primary display; AppKit
    # window frames are bottom-left based.
    screen_frame = screen.frame()
    return {
        "x": frame.origin.x,
        "y": screen_frame.size.height - frame.origin.y - frame.size.height,
        "w": frame.size.width,
        "h": frame.size.height,
        "window": window.windowNumber(),
    }


def sample(request, rects):
    """Average brightness (0..1) under each window-local, bottom-left rect."""
    if request is None:
        return None

    try:
        image = Quartz.CGWindowListCreateImage(
            Quartz.CGRectMake(
                request["x"], request["y"], request["w"], request["h"]
            ),
            Quartz.kCGWindowListOptionOnScreenBelowWindow,
            request["window"],
            # Nominal resolution asks for one pixel per point instead of a
            # Retina-scale grab. We only want an average brightness, so the
            # extra pixels bought nothing — and cost everything: the same
            # capture measured 1020ms at 2x against 28ms at 1x, since the
            # deprecated CGWindowList path scales on the slow road now.
            Quartz.kCGWindowImageBoundsIgnoreFraming
            | Quartz.kCGWindowImageNominalResolution,
        )
    except Exception:
        return None

    if image is None:
        return None

    grabbed = _rgba_bytes(image)
    if grabbed is None:
        return None
    pixels, width, height, row_bytes = grabbed

    scale_x = width / request["w"]
    scale_y = height / request["h"]
    return [
        _luminance(pixels, row_bytes, width, height,
                   rect, scale_x, scale_y, request["h"])
        for rect in rects
    ]


def _rgba_bytes(image):
    """The capture as plain RGBA bytes, or None.

    Reading the CGImage's own buffer means guessing at its channel order —
    the window server hands back BGRA on one chip and RGBA on another, and
    `NSBitmapImageRep` reports only where the alpha sits, not the byte
    order. Guessing wrong is invisible on a grey desktop and completely
    wrong on a coloured one. Drawing once into a context we declared
    ourselves costs a blit of a small image and removes the question.

    The alternative was `colorAtX_y_` per sample plus a colour-space
    conversion each time: 165 PyObjC round trips and 165 ColorSync
    conversions every 0.6 seconds, which a profile of the idle app showed
    as the largest single thing it did.
    """
    width = Quartz.CGImageGetWidth(image)
    height = Quartz.CGImageGetHeight(image)
    if not width or not height:
        return None

    row_bytes = width * 4
    try:
        space = Quartz.CGColorSpaceCreateDeviceRGB()
        context = Quartz.CGBitmapContextCreate(
            None, width, height, 8, row_bytes, space,
            Quartz.kCGImageAlphaPremultipliedLast
            | Quartz.kCGBitmapByteOrder32Big,
        )
        if context is None:
            return None
        Quartz.CGContextDrawImage(
            context, Quartz.CGRectMake(0, 0, width, height), image
        )
        pixels = Quartz.CGBitmapContextGetData(context)
    except Exception:
        return None
    if pixels is None:
        return None
    return bytes(pixels.as_buffer(height * row_bytes)), width, height, row_bytes


def _luminance(pixels, row_bytes, width, height,
               rect, scale_x, scale_y, frame_h):
    if rect is None:
        return None
    rx, ry, rw, rh = rect
    if rw < 1 or rh < 1:
        return None

    left = rx * scale_x
    top = (frame_h - ry - rh) * scale_y  # flip: the bitmap starts top-left
    box_w = rw * scale_x
    box_h = rh * scale_y

    total = 0.0
    samples = 0
    for col in range(GRID_X):
        x = int(left + (col + 0.5) * box_w / GRID_X)
        if not 0 <= x < width:
            continue
        for row in range(GRID_Y):
            y = int(top + (row + 0.5) * box_h / GRID_Y)
            if not 0 <= y < height:
                continue
            at = y * row_bytes + x * 4
            total += (
                0.2126 * pixels[at]
                + 0.7152 * pixels[at + 1]
                + 0.0722 * pixels[at + 2]
            ) / 255.0
            samples += 1

    return total / samples if samples else None


# ------------------------------------------------------- backend interface
#
# `can_capture`, `request_capture`, `request_for` and `sample` above are the
# whole contract, and `win/backdrop_impl.py` answers to the same four names.
# The split into a main-thread half that reads window geometry and a worker
# half that grabs pixels is not a Mac detail — reading pixels is far too
# slow to sit in a render tick on either system — so it is part of the
# interface rather than an implementation choice.
