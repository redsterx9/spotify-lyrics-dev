"""Does the overlay survive another app going full-screen?

Run with the app already running and the screen unlocked:

    python3 tools/fullscreen_check.py

It opens a window, sends it full-screen, and reports whether the overlay is
still listed on screen — the thing that "가사가 안 뜬다" actually means.
"""

import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import Quartz
from AppKit import (NSApplication, NSApplicationActivationPolicyRegular,
                    NSBackingStoreBuffered, NSColor, NSMakeRect, NSWindow,
                    NSWindowCollectionBehaviorFullScreenPrimary,
                    NSWindowStyleMaskClosable, NSWindowStyleMaskResizable,
                    NSWindowStyleMaskTitled)
from Foundation import NSDate, NSRunLoop


def overlay_pid():
    out = subprocess.run(["pgrep", "-f", "run.py|Spotify Lyrics"],
                         capture_output=True, text=True).stdout.split()
    return int(out[0]) if out else None


def on_screen(pid):
    listed = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    return [w for w in listed if w.get("kCGWindowOwnerPID") == pid]


def locked():
    listed = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    return any(w.get("kCGWindowOwnerName") == "loginwindow"
               and w["kCGWindowBounds"]["Width"] > 1000 for w in listed)


def spin(seconds):
    NSRunLoop.currentRunLoop().runUntilDate_(
        NSDate.dateWithTimeIntervalSinceNow_(seconds))


def main():
    if locked():
        print("화면이 잠겨 있습니다. 풀고 다시 실행해 주세요.")
        return 1

    pid = overlay_pid()
    if pid is None:
        print("가사 앱이 실행 중이 아닙니다.")
        return 1

    before = on_screen(pid)
    print(f"전체화면 전:  오버레이 창 {len(before)}개 "
          f"(레벨 {[w.get('kCGWindowLayer') for w in before]})")

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyRegular)
    window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(80, 80, 900, 600),
        NSWindowStyleMaskTitled | NSWindowStyleMaskClosable
        | NSWindowStyleMaskResizable,
        NSBackingStoreBuffered, False)
    window.setTitle_("전체화면 시험")
    window.setBackgroundColor_(NSColor.darkGrayColor())
    window.setCollectionBehavior_(NSWindowCollectionBehaviorFullScreenPrimary)
    window.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    spin(1.0)

    window.toggleFullScreen_(None)
    spin(3.0)          # the transition animates; do not measure through it

    during = on_screen(pid)
    print(f"전체화면 중:  오버레이 창 {len(during)}개 "
          f"(레벨 {[w.get('kCGWindowLayer') for w in during]})")

    covering = sorted({
        (w.get("kCGWindowOwnerName") or "?", w.get("kCGWindowLayer"))
        for w in on_screen_all()
        if (w.get("kCGWindowLayer") or 0) > 25
        and w.get("kCGWindowOwnerPID") != pid
    }, key=lambda i: -i[1])[:5]
    print("우리보다 위:", covering or "없음")

    window.toggleFullScreen_(None)
    spin(2.0)
    print("판정:", "통과 — 전체화면에서도 떠 있습니다" if during
          else "★실패 — 전체화면에서 사라집니다★")
    return 0 if during else 1


def on_screen_all():
    return Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []


if __name__ == "__main__":
    sys.exit(main())
