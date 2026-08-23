import sys
sys.path.insert(0, "/Users/rheegeon/개발/SpotifyLyrics")
from AppKit import (NSApplication, NSImage, NSMakeRect, NSMakeSize, NSColor,
                    NSBezierPath, NSFont, NSFontAttributeName,
                    NSForegroundColorAttributeName, NSBitmapImageRep,
                    NSGraphicsContext)
from Foundation import NSMakePoint
from Foundation import NSAttributedString
NSApplication.sharedApplication()
from spotifylyrics import palette

stops = [(0.98,0.62,0.42),(0.94,0.44,0.55),(0.55,0.45,0.88)]
styles = [("flow","흐름"),("spin","회전"),("pulse","맥박"),("orbit","떠다님"),
          ("breathe","숨쉬기"),("aurora","오로라"),("shimmer","반짝임"),("wave","물결")]
phases = [0.0, 0.25, 0.5, 0.75]
CW, CH, PAD, LBL = 240, 46, 10, 90
W = LBL + len(phases)*(CW+PAD) + PAD
H = len(styles)*(CH+PAD) + PAD + 30
img = NSImage.alloc().initWithSize_(NSMakeSize(W, H))
img.lockFocus()
NSColor.colorWithCalibratedWhite_alpha_(0.11,1).setFill()
NSBezierPath.fillRect_(NSMakeRect(0,0,W,H))
font = NSFont.systemFontOfSize_(13)
white = NSColor.colorWithCalibratedWhite_alpha_(0.85,1)
for pi, ph in enumerate(phases):
    NSAttributedString.alloc().initWithString_attributes_(
        f"위상 {ph}", {NSFontAttributeName: font, NSForegroundColorAttributeName: white}
    ).drawAtPoint_((LBL + pi*(CW+PAD) + CW/2 - 25, H-24))
for si, (code, name) in enumerate(styles):
    y = H - 34 - (si+1)*(CH+PAD) + PAD
    NSAttributedString.alloc().initWithString_attributes_(
        name, {NSFontAttributeName: font, NSForegroundColorAttributeName: white}
    ).drawAtPoint_((10, y + CH/2 - 8))
    for pi, ph in enumerate(phases):
        x = LBL + pi*(CW+PAD)
        r = NSMakeRect(x, y, CW, CH)
        NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(r, 10, 10).setClip()
        palette._gradient_cache.clear()
        # 패턴은 창 원점 기준으로 깔리므로, 셀 원점에 위상을 맞춰야 이음새가 없다
        NSGraphicsContext.currentContext().setPatternPhase_(NSMakePoint(x, y))
        palette.gradient_color(CW, CH, stops, angle=0.0, style=code, phase=ph).setFill()
        NSBezierPath.fillRect_(r)
        NSBezierPath.bezierPathWithRect_(NSMakeRect(0,0,W,H)).setClip()
img.unlockFocus()
rep = NSBitmapImageRep.imageRepWithData_(img.TIFFRepresentation())
rep.representationUsingType_properties_(4, {}).writeToFile_atomically_(
    "/private/tmp/claude-501/-Users-rheegeon----SpotifyLyrics/bf8ea99e-5eb0-42a4-a8f9-fc68864e267e/scratchpad/styles_grid.png", True)
print("saved")
