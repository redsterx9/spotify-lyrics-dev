"""Reads how bright the screen is directly behind each lyric line.

Split into a main-thread half that reads window geometry and a worker half
that grabs pixels, because reading pixels is far too slow to sit in the
render tick.
"""

import Quartz
from AppKit import NSBitmapImageRep

# A photo behind the words is not one brightness. Ten samples per line were
# enough for a plain desktop and far too few for album art, where a bright
# patch under half the line averaged away. The capture is the cost here, not
# the pixels, so the grid can be generous.
GRID_X = 11
GRID_Y = 3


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

    width = Quartz.CGImageGetWidth(image)
    height = Quartz.CGImageGetHeight(image)
    if not width or not height:
        return None

    rep = NSBitmapImageRep.alloc().initWithCGImage_(image)
    if rep is None:
        return None

    scale_x = width / request["w"]
    scale_y = height / request["h"]
    return [
        _luminance(rep, width, height, rect, scale_x, scale_y, request["h"])
        for rect in rects
    ]


def _luminance(rep, width, height, rect, scale_x, scale_y, frame_h):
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
        for row in range(GRID_Y):
            x = int(left + (col + 0.5) * box_w / GRID_X)
            y = int(top + (row + 0.5) * box_h / GRID_Y)
            if not (0 <= x < width and 0 <= y < height):
                continue
            color = rep.colorAtX_y_(x, y)
            if color is None:
                continue
            try:
                color = color.colorUsingColorSpaceName_("NSDeviceRGBColorSpace")
            except Exception:
                continue
            if color is None:
                continue
            total += (
                0.2126 * color.redComponent()
                + 0.7152 * color.greenComponent()
                + 0.0722 * color.blueComponent()
            )
            samples += 1

    return total / samples if samples else None
