"""What is sitting on top of the lyrics right now?

"가사가 안 뜬다" in a full-screen app is almost never the window going away
— it stays in the window list — but something drawing over it. This prints
the windows above the overlay that overlap it, which is the thing to look
at while the app in question is full-screen.

    python3 tools/fullscreen_check.py            # look once
    python3 tools/fullscreen_check.py --watch    # keep looking, every 2s

Run it, switch to the app that hides the lyrics, put it full-screen, and
read what comes out. A synthetic full-screen window is no substitute: a
plain NSWindow puts its content at layer 0 and only a 33pt strip at 26, so
it cannot reproduce what a browser does with its own chrome.
"""

import subprocess
import sys
import time

import Quartz


def overlay_windows():
    pids = subprocess.run(["pgrep", "-f", "run.py|Spotify Lyrics"],
                          capture_output=True, text=True).stdout.split()
    if not pids:
        return None, []
    wanted = {int(p) for p in pids}
    listed = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    mine = [w for w in listed
            if w.get("kCGWindowOwnerPID") in wanted
            and (w.get("kCGWindowLayer") or 0) > 0]
    return listed, mine


def locked(listed):
    return any(w.get("kCGWindowOwnerName") == "loginwindow"
               and w["kCGWindowBounds"]["Width"] > 1000 for w in listed)


def overlap(a, b):
    wide = min(a["X"] + a["Width"], b["X"] + b["Width"]) - max(a["X"], b["X"])
    tall = min(a["Y"] + a["Height"], b["Y"] + b["Height"]) - max(a["Y"], b["Y"])
    return max(wide, 0) * max(tall, 0)


def report():
    listed, mine = overlay_windows()
    if listed is None:
        print("가사 앱이 실행 중이 아닙니다.")
        return 1
    if locked(listed):
        print("화면이 잠겨 있습니다 — 모든 창이 목록에서 사라져 검사가 무의미합니다.")
        return 1
    if not mine:
        print("가사 창이 화면에 없습니다. Spotify 가 재생 중인지 확인하세요.")
        return 1

    box = mine[0]["kCGWindowBounds"]
    level = mine[0].get("kCGWindowLayer") or 0
    area = max(box["Width"] * box["Height"], 1)
    print(f"가사 창: 레벨 {level}  "
          f"{round(box['X'])},{round(box['Y'])} "
          f"{round(box['Width'])}x{round(box['Height'])}")

    blockers = []
    for w in listed:
        if w.get("kCGWindowOwnerPID") == mine[0].get("kCGWindowOwnerPID"):
            continue
        if (w.get("kCGWindowLayer") or 0) <= level:
            continue
        name = w.get("kCGWindowOwnerName") or "?"
        if name == "Window Server":      # always up there, never in the way
            continue
        share = overlap(box, w["kCGWindowBounds"]) / area
        if share > 0.01:
            blockers.append((share, name, w.get("kCGWindowLayer")))

    if not blockers:
        print("가사 위를 덮는 창: 없음 — 보여야 정상입니다")
        return 0
    for share, name, lvl in sorted(blockers, reverse=True):
        print(f"  ★ {name} (레벨 {lvl}) 이 가사 영역의 {share:.0%} 를 덮습니다")
    print("→ OVERLAY_LEVEL 을 저 레벨보다 높게 올려야 합니다")
    return 1


def main():
    if "--watch" not in sys.argv:
        return report()
    print("2초마다 확인합니다. 문제 앱을 전체화면으로 두세요. (Ctrl+C 로 종료)")
    try:
        while True:
            print("-" * 52)
            report()
            time.sleep(2)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
