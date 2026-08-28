"""A single command that reports why the overlay is not showing up.

Written for machines we cannot sit in front of: the friend runs one thing
and pastes what it says. Every line answers a question we would otherwise
have to ask over messages.
"""

import platform
import subprocess
import sys

OK, BAD, MEH = "✓", "❌", "·"


def _line(mark, label, value):
    print(f"  {mark} {label:26s} {value}")


def _machine():
    print("\n[ 이 맥 ]")
    arch = platform.machine()
    _line(OK, "칩", f"{arch} ({'애플 실리콘' if arch == 'arm64' else '인텔'})")
    version = platform.mac_ver()[0]
    _line(OK, "macOS", version)
    major = int(version.split(".")[0]) if version else 0
    if major < 26:
        _line(MEH, "유리 배경", "macOS 26 이상에서만 됩니다 (나머지는 다 동작)")
    _line(OK, "Python", sys.version.split()[0])
    _line(OK, "실행 파일", sys.executable)


def _libraries():
    print("\n[ 라이브러리 ]")
    for module, why in (("AppKit", "화면 그리기"), ("Quartz", "화면 밝기"),
                        ("requests", "가사 받기"), ("PIL", "앨범 색"),
                        ("pykakasi", "일본어 발음"), ("pypinyin", "중국어 발음"),
                        ("korean_romanizer", "한국어 발음"),
                        ("anyascii", "그 밖의 발음")):
        try:
            __import__(module)
            _line(OK, why, module)
        except ImportError:
            _line(MEH, why, f"{module} 없음")


def _spotify():
    print("\n[ Spotify ]")
    from . import sources

    state = sources.get_spotify_state()
    if state is None:
        reason = sources.last_state_error()
        if reason:
            # This is the line that was missing. Every ✓ above can pass while
            # the app is dead, because the one thing that stops it — macOS
            # refusing the Apple Events permission — used to come back as a
            # bare "nothing is playing".
            _line(BAD, "상태", f"읽지 못했습니다 — {reason}")
            if "-1743" in reason or "권한" in reason:
                _line(MEH, "고치는 법",
                      "시스템 설정 → 개인정보 보호 및 보안 → 자동화 에서 "
                      "이 앱의 Spotify 항목을 켜 주세요")
        elif not sources.spotify_running():
            _line(BAD, "상태", "Spotify 가 안 켜져 있습니다")
        else:
            _line(BAD, "상태", "정지 상태 — 재생 중에 다시 실행해 주세요")
        return None
    _line(OK, "지금 곡", f"{state['name']} — {state['artist']}")
    _line(OK, "재생 중", "예" if state["playing"] else "아니오 (일시정지면 가사가 숨습니다)")
    _line(OK if state["artwork"] else MEH, "앨범 아트",
          state["artwork"][:48] if state["artwork"] else "없음 (색은 기본값으로)")
    return state


def _notifications():
    """Check that Spotify's broadcast reaches us, and put playback back.

    This nudges playback to make Spotify say something. Nudging it twice was
    meant to leave things as they were, but nothing checked: if the second
    call failed — a refused permission, Spotify busy — the diagnostic walked
    off having paused somebody's music, which is a rude thing for a tool
    called "doctor" to do. The state is read first and restored explicitly.
    """
    print("\n[ Spotify 알림 구독 ]")
    from Foundation import (NSDistributedNotificationCenter, NSObject,
                            NSRunLoop, NSDate)
    from . import sources

    before = sources.get_spotify_state()
    if before is None:
        _line(MEH, "알림", "재생 중이 아니라 확인하지 못했습니다")
        return

    got = []

    class Spy(NSObject):
        def heard_(self, note):
            got.append(note.name())

    spy = Spy.alloc().init()
    NSDistributedNotificationCenter.defaultCenter(
    ).addObserver_selector_name_object_(
        spy, "heard:", "com.spotify.client.PlaybackStateChanged", None
    )

    def nudge():
        subprocess.run(["osascript", "-e",
                        'tell application "Spotify" to playpause'],
                       capture_output=True)

    try:
        nudge()
        NSRunLoop.currentRunLoop().runUntilDate_(
            NSDate.dateWithTimeIntervalSinceNow_(2.0))
    finally:
        # Put it back the way it was, and say so if we could not.
        for _ in range(3):
            after = sources.get_spotify_state()
            if after is not None and after["playing"] == before["playing"]:
                break
            nudge()
            NSRunLoop.currentRunLoop().runUntilDate_(
                NSDate.dateWithTimeIntervalSinceNow_(0.8))
        else:
            _line(MEH, "재생 상태",
                  "원래대로 되돌리지 못했습니다 — 직접 재생해 주세요")

    if got:
        _line(OK, "알림", f"{len(got)}건 도착 — 곡 전환에 바로 반응합니다")
    else:
        _line(MEH, "알림", "안 옴 — 5초마다 직접 물어보는 쪽으로 동작합니다")


def _screens(overlay):
    from AppKit import NSScreen

    print("\n[ 화면과 오버레이 창 ]")
    for i, screen in enumerate(NSScreen.screens()):
        full, vis = screen.frame(), screen.visibleFrame()
        _line(OK, f"화면 {i + 1}",
              f"{int(full.size.width)}x{int(full.size.height)} "
              f"(메뉴바 제외 {int(vis.size.height)})")

    frame = overlay.window.frame()
    _line(OK, "오버레이 위치",
          f"x={int(frame.origin.x)} y={int(frame.origin.y)} "
          f"{int(frame.size.width)}x{int(frame.size.height)}")
    from .overlay import OVERLAY_LEVEL

    level = overlay.window.level()
    _line(OK if level >= OVERLAY_LEVEL else BAD, "창 레벨",
          f"{level} (전체화면 앱 위에 뜨려면 {OVERLAY_LEVEL} 이상)")

    # Anything sitting above us covers the lyrics wherever the two overlap.
    import Quartz as _Q
    listed = _Q.CGWindowListCopyWindowInfo(
        _Q.kCGWindowListOptionOnScreenOnly, _Q.kCGNullWindowID) or []
    higher = sorted({
        (w.get("kCGWindowOwnerName") or "?", w.get("kCGWindowLayer"))
        for w in listed
        if (w.get("kCGWindowLayer") or 0) > level
        and (w.get("kCGWindowOwnerName") or "") not in ("Window Server", "Dock")
    }, key=lambda item: -item[1])[:4]
    if higher:
        _line(MEH, "우리보다 위에 있는 창",
              ", ".join(f"{name}({lvl})" for name, lvl in higher))
    _line(OK if overlay.window.isVisible() else BAD,
          "창이 떠 있나", "예" if overlay.window.isVisible() else "아니오")

    # A window that was just ordered front is not in the server's list until
    # the run loop has turned at least once. Give it that, then believe it.
    import Quartz
    from Foundation import NSRunLoop, NSDate

    mine = []
    for _ in range(10):
        NSRunLoop.currentRunLoop().runUntilDate_(
            NSDate.dateWithTimeIntervalSinceNow_(0.15))
        listed = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
        mine = [w for w in (listed or [])
                if w.get("kCGWindowNumber") == overlay.window.windowNumber()]
        if mine:
            break
    if mine:
        _line(OK, "화면 목록에 있나", "예 — 창이 실제로 화면에 올라와 있습니다")
    else:
        _line(BAD, "화면 목록에 있나",
              "아니오 — 창은 있다는데 화면에 안 올라옵니다. "
              "이게 '안 보인다' 의 원인입니다.")


def _screen_recording(overlay):
    print("\n[ 화면 기록 권한 ]")
    from . import backdrop

    _line(OK if backdrop.can_capture() else BAD, "권한",
          "허용됨" if backdrop.can_capture() else "거부됨 — 시스템 설정에서 켜주세요")
    request = backdrop.request_for(overlay.window)
    if request is None:
        _line(MEH, "확인 불가", "창 위치를 못 읽었습니다")
        return
    levels = backdrop.sample(request, [(0, 0, 40, 20)])
    if levels and levels[0] is not None:
        _line(OK, "배경 밝기 읽기", f"성공 (밝기 {levels[0]:.2f})")
    else:
        _line(MEH, "배경 밝기 읽기",
              "실패 — 시스템 설정 › 개인정보 보호 › 화면 기록 에서 "
              "터미널(또는 Python)을 켜주세요. 글자색 자동 조절만 영향받습니다.")


def run():
    from AppKit import NSApplication
    NSApplication.sharedApplication()
    from .overlay import Overlay
    from .config import config, CONFIG_PATH

    print("=" * 56)
    print("  가사 오버레이 진단")
    print("=" * 56)

    _machine()
    _libraries()
    state = _spotify()
    _notifications()

    overlay = Overlay.alloc().init()
    overlay.show()
    _screens(overlay)
    _screen_recording(overlay)

    print("\n[ 설정 ]")
    _line(OK, "설정 파일", CONFIG_PATH)
    from . import textproc, updates
    _line(OK, "업데이트 채널", "설정됨" if updates.configured() else "없음")
    trouble = textproc.last_error()
    _line(OK if trouble is None else MEH, "온라인 번역기",
          "정상" if trouble is None else
          ("요청 한도 초과 — 잠시 뒤 자동 재시도" if trouble == "limit"
           else "연결 실패"))
    for key in ("enabled", "corner", "margin_top", "margin_right",
                "glass", "text_gradient", "adaptive_contrast",
                "translate_enabled", "romanize_enabled"):
        _line(OK, key, str(config.get(key)))

    if state and not config.get("enabled"):
        print("\n  ※ '가사 표시' 가 꺼져 있습니다. --on 으로 켜세요.")
    print("\n이 내용을 그대로 복사해서 보내주시면 됩니다.\n")
