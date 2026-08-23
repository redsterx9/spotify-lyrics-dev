"""Sample every motion preset's real trajectory and report its character.

Adding names to a list is easy; adding motions that actually differ is the
work. This drives the same animation the overlay uses and reads the
presentation layer, so what it prints is what the eye gets.
"""

import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from AppKit import NSApplication, NSMakeRect, NSView, NSWindow
from AppKit import NSBackingStoreBuffered, NSWindowStyleMaskBorderless
from Foundation import NSDate, NSRunLoop

NSApplication.sharedApplication()

from spotifylyrics.config import config          # noqa: E402
from spotifylyrics import overlay as ov          # noqa: E402

STEP = 40.0
FPS = 60.0


def trace(preset):
    config.set("motion_preset", preset)
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, 200, 200), NSWindowStyleMaskBorderless,
        NSBackingStoreBuffered, False)
    view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 100, 40))
    view.setWantsLayer_(True)
    window.contentView().addSubview_(view)
    window.orderFront_(None)

    layer = view.layer()
    layer.addAnimation_forKey_(ov.scroll_animation(STEP), "scroll")

    samples = []
    for _ in range(int(FPS * 1.6)):
        NSRunLoop.currentRunLoop().runUntilDate_(
            NSDate.dateWithTimeIntervalSinceNow_(1.0 / FPS))
        pres = layer.presentationLayer()
        value = pres.valueForKeyPath_("transform.translation.y") if pres else None
        samples.append(float(value or 0.0))
    window.orderOut_(None)
    return samples


def describe(samples):
    """Where it goes, how far past, and when it stops."""
    if not samples:
        return None
    below = min(samples)              # negative = started below the mark
    above = max(samples)              # positive = sailed past it
    settled = len(samples)
    for i in range(len(samples) - 1, 0, -1):
        if abs(samples[i]) > 0.6:
            settled = i + 1
            break
    crossings = sum(
        1 for a, b in zip(samples, samples[1:])
        if (a > 0.5) != (b > 0.5)
    )
    # When it passes the halfway mark, as a share of the time it takes to
    # settle. Early means it leaps and coasts; late means it waits and then
    # goes. Two curves with the same length and no overshoot can still feel
    # nothing alike, and this is the difference.
    half = None
    for i, value in enumerate(samples[:settled]):
        if value >= -STEP / 2:
            half = i / max(settled, 1)
            break
    return {
        "settle": settled / FPS,
        "overshoot": max(0.0, above),
        "windup": max(0.0, -below - STEP),
        "swings": crossings,
        "half": half if half is not None else 0.0,
    }


def main():
    keep = config.get("motion_preset")
    print(f"{'움직임':12s}{'멎는 시간':>10s}{'지나침':>9s}{'되돌림':>9s}"
          f"{'왕복':>7s}{'절반 지점':>11s}")
    for code in ("apple", "youtube", "snap", "glide", "drift",
                 "overshoot", "bounce", "dip", "hold"):
        d = describe(trace(code))
        print(f"{code:12s}{d['settle']:9.2f}s{d['overshoot']:8.1f}pt"
              f"{d['windup']:8.1f}pt{d['swings']:6d}{d['half']:10.0%}")
    config.set("motion_preset", keep)


if __name__ == "__main__":
    main()
