"""각 모양이 한 바퀴 돌아 제자리로 오는지: 마지막 프레임 ↔ 첫 프레임 차이를
   보통 프레임 간 차이와 비교한다. 비율이 크면 눈에 띄는 '툭' 이다."""
import sys
sys.path.insert(0, "/Users/rheegeon/개발/SpotifyLyrics")
from AppKit import (NSApplication, NSBitmapImageRep, NSMakeRect,
                    NSGraphicsContext, NSBezierPath)
NSApplication.sharedApplication()
from spotifylyrics import palette

stops = [(0.98,0.62,0.42),(0.94,0.44,0.55),(0.55,0.45,0.88)]
W, H, N = 200, 28, 60

def frame(style, phase):
    palette._gradient_cache.clear()
    c = palette.gradient_color(W, H, stops, angle=0.0, style=style, phase=phase)
    rep = NSBitmapImageRep.alloc().initWithBitmapDataPlanes_pixelsWide_pixelsHigh_bitsPerSample_samplesPerPixel_hasAlpha_isPlanar_colorSpaceName_bytesPerRow_bitsPerPixel_(
        None, W, H, 8, 4, True, False, 'NSCalibratedRGBColorSpace', 0, 0)
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.setCurrentContext_(NSGraphicsContext.graphicsContextWithBitmapImageRep_(rep))
    c.setFill(); NSBezierPath.fillRect_(NSMakeRect(0,0,W,H))
    NSGraphicsContext.restoreGraphicsState()
    out = []
    for y in (7, 14, 21):
        for x in range(0, W, 4):
            p = rep.colorAtX_y_(x, y)
            out += [p.redComponent(), p.greenComponent(), p.blueComponent()]
    return out

def diff(a, b):
    return sum(abs(x-y) for x, y in zip(a, b)) / len(a)

print(f"{'모양':10s}{'보통 프레임차':>14s}{'이음새 차':>12s}{'비율':>8s}   판정")
for style in palette.ANIMATED_STYLES:
    fs = [frame(style, k / N) for k in range(N)]
    steps = [diff(fs[i], fs[i+1]) for i in range(N-1)]
    typical = sorted(steps)[len(steps)//2]
    seam = diff(fs[-1], fs[0])
    ratio = seam / typical if typical > 1e-6 else 999
    verdict = "이어짐" if ratio < 2.5 else "★툭 끊김★"
    print(f"{style:10s}{typical:14.4f}{seam:12.4f}{ratio:8.1f}   {verdict}")
