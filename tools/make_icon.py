"""Draw the app icon and write build/AppIcon.icns.

Kept as code rather than a checked-in binary so the icon can follow the app:
it is the same gradient the lyrics are painted with, over the rounded square
macOS expects, with a lyric line resting on it.
"""

import os
import subprocess
import sys

from AppKit import (NSApplication, NSBezierPath, NSBitmapImageRep, NSColor,
                    NSFont, NSFontAttributeName, NSForegroundColorAttributeName,
                    NSGradient, NSGraphicsContext, NSMakePoint, NSMakeRect,
                    NSMakeSize, NSShadow, NSShadowAttributeName)
from Foundation import NSAttributedString

NSApplication.sharedApplication()

# The same peach → rose → lavender the overlay falls back to.
STOPS = [(0.99, 0.66, 0.45), (0.95, 0.45, 0.56), (0.55, 0.45, 0.90)]


def _colors():
    return [
        NSColor.colorWithCalibratedRed_green_blue_alpha_(*rgb, 1.0)
        for rgb in STOPS
    ]


def draw(size):
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, size, size, 8, 4, True, False, "NSCalibratedRGBColorSpace", 0, 0
    )
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(
        NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep)
    )

    # macOS rounds its icons at just under a quarter of the side, inset a
    # little so the shape does not touch the edge of the tile.
    inset = size * 0.085
    body = NSMakeRect(inset, inset, size - 2 * inset, size - 2 * inset)
    radius = (size - 2 * inset) * 0.225
    shape = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
        body, radius, radius
    )
    shape.addClip()
    NSGradient.alloc().initWithColors_(_colors()).drawInRect_angle_(body, -35.0)

    # Three bars for three lines of lyrics, the middle one lit like the line
    # being sung.
    bar_h = size * 0.062
    widths = (0.42, 0.60, 0.34)
    alphas = (0.45, 1.0, 0.55)
    top = size * 0.60
    for i, (share, alpha) in enumerate(zip(widths, alphas)):
        width = body.size.width * share
        x = body.origin.x + body.size.width * 0.86 - width
        y = top - i * (bar_h * 2.05)
        NSColor.colorWithCalibratedWhite_alpha_(1.0, alpha).setFill()
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(x, y, width, bar_h), bar_h / 2, bar_h / 2
        ).fill()

    NSGraphicsContext.restoreGraphicsState()
    return rep


def main():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    iconset = os.path.join(root, "build", "AppIcon.iconset")
    os.makedirs(iconset, exist_ok=True)

    for base in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = base * scale
            rep = draw(px)
            data = rep.representationUsingType_properties_(4, {})  # PNG
            name = f"icon_{base}x{base}{'@2x' if scale == 2 else ''}.png"
            data.writeToFile_atomically_(os.path.join(iconset, name), True)

    out = os.path.join(root, "build", "AppIcon.icns")
    subprocess.run(["iconutil", "-c", "icns", iconset, "-o", out], check=True)
    print("만들었습니다:", out)


if __name__ == "__main__":
    main()
