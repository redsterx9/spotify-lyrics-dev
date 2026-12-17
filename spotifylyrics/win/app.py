"""Tray controller: polls the player, fetches lyrics, drives the overlay.

The counterpart of `mac/app.py`. Everything either of them actually decides
lives in `core.controller` — the playhead, which five lines are on screen,
when to fetch, what counts as trouble — so what is left here is the part
that is genuinely about Windows: a notification-area icon instead of a
menu-bar item, a Qt event loop instead of an AppKit one, and the places
where the two systems disagree about what a keyboard shortcut is called.
"""

import os
import sys
import time

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QSystemTrayIcon

from ..core import controller, geometry, i18n, paths, player, safety, updates
from ..core.config import TRIGGER_PATH, config
from . import backdrop_impl as backdrop
from . import icon as icon_mod
from .overlay import Overlay


class TrayApp:
    def __init__(self, app):
        self.app = app
        self.cache = {}
        self.in_flight = set()
        self.current_key = None
        self.entry = None
        self.dark_flags = None
        self.pending_levels = None
        self.sampling = False
        self.next_backdrop = 0.0
        self.next_trigger = 0.0
        self.next_status = 0.0
        self.trouble = None
        self.demo = False
        self.playhead = controller.Playhead()
        self.poller = controller.Poller()
        self._dark_tray = None

        # Before anything reads a language setting.
        config.resolve_language(i18n.reading_language())

        self.overlay = Overlay()
        self.settings = None          # built on demand; see openSettings
        self.tour = None
        self._build_tray()
        config.subscribe(self._on_config_change)

        player.subscribe(self._on_player_change)
        self.poller.start()

        self.tick_timer = QTimer()
        self.tick_timer.timeout.connect(self._tick)
        self.tick_timer.start(int(controller.FRAME_INTERVAL * 1000))

        # Not at launch — the first seconds belong to getting lyrics up.
        QTimer.singleShot(20_000, self._check_updates)
        self.update_timer = QTimer()
        self.update_timer.timeout.connect(self._check_updates)
        self.update_timer.start(int(controller.UPDATE_INTERVAL * 1000))

        self.pending_tour = not config.get("tutorial_seen")

    # ------------------------------------------------------------ tray icon

    def _build_tray(self):
        self.tray = QSystemTrayIcon()
        menu = QMenu()

        # Sits at the top and stays hidden until something is actually
        # wrong. A fault the listener cannot see is a fault they cannot fix.
        self.fault_action = QAction("", menu)
        self.fault_action.triggered.connect(self._open_fault)
        self.fault_action.setVisible(False)
        menu.addAction(self.fault_action)
        self.fault_sep = menu.addSeparator()
        self.fault_sep.setVisible(False)

        self.toggle_action = QAction("", menu)
        self.toggle_action.setCheckable(True)
        self.toggle_action.triggered.connect(self.toggle_overlay)
        menu.addAction(self.toggle_action)

        self.settings_action = QAction("", menu)
        # Windows spells this Ctrl, and the comma is the same convention
        # Windows apps have borrowed for preferences. Shown on the menu item
        # so it is discoverable, and bound for real inside the window.
        self.settings_action.setShortcut("Ctrl+,")
        self.settings_action.triggered.connect(self.open_settings)
        menu.addAction(self.settings_action)

        self.tour_action = QAction("", menu)
        self.tour_action.triggered.connect(self.open_tour)
        menu.addAction(self.tour_action)

        menu.addSeparator()
        self.quit_action = QAction("", menu)
        self.quit_action.setShortcut("Ctrl+Q")
        self.quit_action.triggered.connect(self.quit)
        menu.addAction(self.quit_action)

        self.tray.setContextMenu(menu)
        # Windows convention: a left click on a tray icon opens the thing,
        # a right click opens the menu. macOS opens the menu either way,
        # which would feel wrong here.
        self.tray.activated.connect(self._tray_activated)
        self.menu = menu
        self._relabel_menu()
        self._sync_toggle_title()
        self._sync_status(force=True)
        self.tray.show()

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.open_settings()

    def _relabel_menu(self):
        """Write the menu in whatever language the interface speaks."""
        self.tray.setToolTip(
            i18n.t("Spotify 가사 오버레이", "Spotify Lyrics Overlay"))
        self.settings_action.setText(i18n.t("설정...", "Settings…"))
        self.tour_action.setText(i18n.t("둘러보기", "Take the tour"))
        self.quit_action.setText(i18n.t("종료", "Quit"))
        self._sync_toggle_title()

    def _sync_toggle_title(self):
        """Say which way the switch goes, and tick it."""
        on = config.get("enabled")
        self.toggle_action.setText(
            i18n.t("가사 숨기기", "Hide lyrics") if on
            else i18n.t("가사 보이기", "Show lyrics"))
        self.toggle_action.setChecked(bool(on))

    def _sync_status(self, force=False):
        """Put whatever is wrong into the tray, or take it back out."""
        trouble = self._trouble()
        dark = icon_mod.taskbar_is_dark()
        if trouble == self.trouble and dark == self._dark_tray and not force:
            return
        self.trouble = trouble
        self._dark_tray = dark

        self.tray.setIcon(icon_mod.tray_icon(dark, warning=trouble is not None))
        self.fault_action.setVisible(trouble is not None)
        self.fault_sep.setVisible(trouble is not None)
        if trouble is not None:
            self.fault_action.setText(trouble["menu"])
            self.fault_action.setData(trouble.get("action"))

    def _trouble(self):
        """The one fault worth interrupting somebody over, or None.

        Shorter than the Mac's list, and honestly so. Two of the three
        things that can go wrong there are permissions macOS makes you
        grant — Automation and Screen Recording — and Windows asks for
        neither. What is left is the one failure that genuinely stops this
        app dead here: nothing is reporting to the system's now-playing
        service, so there is no playhead and there can be no synced lyrics.
        """
        from . import player_impl

        if not player_impl.available():
            return {
                "line": i18n.t("재생 정보를 읽을 수 없습니다",
                               "Playback cannot be read"),
                "detail": i18n.t("winsdk 라이브러리가 필요합니다",
                                 "The winsdk library is missing"),
                "menu": i18n.t("⚠︎ 재생 정보 라이브러리 없음",
                               "⚠︎ Playback library missing"),
                "action": "log",
            }
        if player.player_running() and player.last_state_error() is not None:
            app = "음악" if player.active_player() == "music" else "Spotify"
            app_en = "Music" if player.active_player() == "music" else "Spotify"
            return {
                "line": i18n.t(f"{app} 재생 정보를 읽지 못했습니다",
                               f"{app_en} playback could not be read"),
                "detail": i18n.t("잠시 뒤 다시 시도합니다",
                                 "Trying again shortly"),
                "menu": i18n.t("⚠︎ 자세한 내용 보기…", "⚠︎ See what happened…"),
                "action": "log",
            }
        return None

    def _open_fault(self):
        """Take the listener to whatever will explain the fault.

        macOS can send somebody straight to the exact switch they have to
        flip, because the fault there is always a permission. Here it is
        not, so the honest destination is the log — opened in whatever they
        read text files with, rather than in a dialog they cannot copy from.
        """
        target = safety.LOG_PATH
        try:
            if os.path.exists(target):
                os.startfile(target)                       # noqa: S606
            else:
                os.startfile(os.path.dirname(target))      # noqa: S606
        except Exception as error:
            safety.log(f"[로그 열기] {error}")
            QMessageBox.information(
                None, i18n.t("기록", "Log"),
                i18n.t(f"기록 파일: {target}", f"The log is at {target}"))

    # -------------------------------------------------------------- actions

    def toggle_overlay(self):
        config.set("enabled", not config.get("enabled"))

    def open_settings(self):
        if self.settings is None:
            from .settings_window import SettingsWindow
            self.settings = SettingsWindow()
        self.settings.present()

    def open_tour(self):
        if self.tour is None:
            from .tutorial import TourWindow
            self.tour = TourWindow(self.overlay, self._set_demo)
        self.tour.present()

    def quit(self):
        self.poller.stop()
        self.overlay.hide_overlay()
        self.tray.hide()
        self.app.quit()

    def _set_demo(self, on):
        """While the tour drives the HUD, stop feeding it real playback."""
        self.demo = on
        if not on:
            self.current_key = None   # force a fresh render from real state

    def _on_player_change(self, name, state):
        """A change arrived from the system rather than from our poll."""
        if state is None:
            self.poller.wake()
            return
        if player.active_player() != name:
            return
        self.poller.believe(state)

    def _on_config_change(self, key):
        self._sync_toggle_title()
        # `None` means a reset: every key at once.
        if key in (None, "ui_language"):
            self._relabel_menu()
        if key in (None, "ui_language"):
            self._sync_status(force=True)
        if key in (None, "player"):
            self.poller.snapshot = None
            self.poller.wake()
        if key in (None, "translate_enabled", "romanize_enabled",
                   "target_lang", "skip_langs", "show_credits"):
            # These change what we need to have fetched, so start over.
            self.cache.clear()
            self.current_key = None
            self.entry = None

    # ----------------------------------------------------------------- loop

    @safety.guard("메인 틱")
    def _tick(self):
        now = time.monotonic()
        if self.pending_tour:
            self.pending_tour = False
            self.open_tour()

        if now >= self.next_trigger:
            self.next_trigger = now + controller.TRIGGER_INTERVAL
            self._check_trigger()

        if now >= self.next_status:
            self.next_status = now + controller.STATUS_INTERVAL
            self._sync_status()

        if not config.get("enabled"):
            self.overlay.hide_overlay()
            return

        if self.demo:
            # The tour supplies the words; the overlay still has to read the
            # desktop behind it. Colour runs on the overlay's own timer.
            self._update_backdrop({"artwork": ""})
            return

        snapshot = self.poller.snapshot
        state = snapshot[0] if snapshot else None

        if state is None:
            # "Nothing is playing" and "we cannot read what is playing" are
            # different answers, and the second one used to look exactly
            # like the first: an empty screen and a line in a log file.
            trouble = self.trouble
            if trouble is not None and trouble["line"]:
                self._show_message(trouble["line"], trouble["detail"])
                return
            if snapshot is not None:
                self.overlay.hide_overlay()
            return

        taken_at = snapshot[1]
        if not state["playing"]:
            self.overlay.hide_overlay()
            return

        key = (state["artist"], state["name"])
        if key != self.current_key:
            self.current_key = key
            # The settings window names the song whose timing it is moving.
            player.set_now_playing(key)
            self.entry = None
            self.playhead.reset()
            if key not in self.cache:
                controller.fetch(key, state, self.cache, self.in_flight)

        position = self.playhead.advance(state, now, taken_at)
        state = dict(state, position=position)

        self.entry = self.cache.get(key)
        # Credits are measured out of the picture: they are the longest
        # lines in many songs, and sizing the window to them stretched it
        # far past anything the lyrics needed. They wrap instead.
        body = controller.body_lines(self.entry) if self.entry else []
        if body:
            self.overlay.set_track_lines(
                [text for _stamp, text in body],
                controller.sub_lines(self.entry, len(body)))
        self.overlay.set_tempo(self.entry.get("bpm") if self.entry else None)
        self._update_backdrop(state)
        self._render(state)
        self.overlay.show_overlay()

    def _render(self, state):
        entry = self.entry
        self.overlay.set_sub_kinds(controller.sub_kinds_for(entry))

        if not (entry and entry["lines"]):
            signature, measured, rows = controller.card_rows(
                state, entry, self.current_key in self.in_flight)
            self.overlay.set_sub_kinds([])
            self.overlay.set_track_lines(measured)
            self.overlay.show_rows(signature, rows)
            self.overlay.show_overlay()
            return

        idx, rows = controller.rows_for(entry, state["position"],
                                        self.current_key)
        self.overlay.show_rows(idx, rows)

    def _show_message(self, line, detail):
        signature, measured, rows = controller.message_rows(line, detail)
        self.overlay.set_sub_kinds([])
        self.overlay.set_track_lines(measured)
        self.overlay.show_rows(signature, rows)
        self.overlay.show_overlay()

    def _update_backdrop(self, state):
        """Re-read the screen behind each lyric line every so often.

        Reading pixels is far too slow for the render tick, so a worker does
        it and the result is folded in whenever it arrives.
        """
        album = state.get("artwork") or None

        if not config.get("adaptive_contrast"):
            self.overlay.set_backdrop([True] * geometry.SLOT_COUNT, album)
            return

        levels = self.pending_levels
        if levels is not None:
            self.pending_levels = None
            self.dark_flags = geometry.fold_backdrop(
                levels, self.dark_flags or [True] * geometry.SLOT_COUNT)

        now = time.monotonic()
        if now >= self.next_backdrop and not self.sampling:
            self.next_backdrop = now + controller.BACKDROP_INTERVAL
            self._start_sample()

        self.overlay.set_backdrop(
            self.dark_flags or [True] * geometry.SLOT_COUNT, album)

    def _start_sample(self):
        # Window geometry has to be read here on the UI thread; the capture
        # and the pixel maths are safe to hand off.
        request = backdrop.request_for(self.overlay)
        if request is None:
            return
        rects = self.overlay.text_rects()
        self.sampling = True

        @safety.guard("배경 밝기 읽기")
        def measure():
            self.pending_levels = backdrop.sample(request, rects)

        def worker():
            try:
                measure()
            finally:
                self.sampling = False

        import threading
        threading.Thread(target=worker, daemon=True,
                         name="backdrop-sample").start()

    def _check_trigger(self):
        """Act on a command left by a second launch of the app."""
        try:
            with open(TRIGGER_PATH, encoding="utf-8") as fh:
                command = fh.read().strip()
            os.remove(TRIGGER_PATH)
        except OSError:
            return

        if command == "settings":
            self.open_settings()
        elif command == "toggle":
            self.toggle_overlay()
        elif command in ("on", "off"):
            # Explicit beats toggle: a second process cannot see which way
            # the running copy is currently set.
            config.set("enabled", command == "on")
        elif command == "tutorial":
            self.open_tour()
        elif command == "quit":
            self.quit()

    @safety.guard("업데이트 확인")
    def _check_updates(self):
        """Look for a new build, on a worker so nothing waits on the network."""
        import threading

        def worker():
            release = updates.check()
            if release is None:
                return
            if release.get("version") == config.get("update_skipped"):
                return
            QTimer.singleShot(0, lambda: self._offer_update(release))

        threading.Thread(target=worker, daemon=True).start()

    @safety.guard("업데이트 안내")
    def _offer_update(self, release):
        notes = (release.get("notes") or {}).get(i18n.ui_language(), "")
        box = QMessageBox()
        box.setWindowTitle(i18n.t("업데이트", "Update"))
        box.setText(i18n.t(f"새 버전 {release['version']} 이 나왔습니다",
                           f"Version {release['version']} is available"))
        box.setInformativeText(notes or i18n.t("지금 받아서 다시 열까요?",
                                               "Download it and reopen?"))
        now = box.addButton(i18n.t("업데이트", "Update"),
                            QMessageBox.AcceptRole)
        box.addButton(i18n.t("나중에", "Later"), QMessageBox.RejectRole)
        skip = box.addButton(i18n.t("이 버전 건너뛰기", "Skip this one"),
                             QMessageBox.DestructiveRole)
        box.exec()
        if box.clickedButton() is now:
            self._install_update(release)
        elif box.clickedButton() is skip:
            config.set("update_skipped", release.get("version", ""))

    def _install_update(self, release):
        import threading

        def worker():
            staged = updates.download_and_stage(release)
            QTimer.singleShot(0, lambda: self._finish_update(staged))

        threading.Thread(target=worker, daemon=True).start()

    def _finish_update(self, staged):
        if staged and updates.install(staged):
            self.quit()
            return
        QMessageBox.warning(
            None, i18n.t("업데이트", "Update"),
            i18n.t("업데이트하지 못했습니다.\n"
                   "받은 파일이 올바르게 서명되지 않았거나 내려받지 "
                   f"못했습니다.\n자세한 내용은 {safety.LOG_PATH} 에 있습니다.",
                   "The update could not be installed.\n"
                   "The download failed or was not signed by the same "
                   f"developer.\nSee {safety.LOG_PATH} for details."))


def _send_trigger(command):
    paths.ensure(TRIGGER_PATH)
    with open(TRIGGER_PATH, "w", encoding="utf-8") as fh:
        fh.write(command)


def _claim_single_instance():
    """One copy of the app at a time — see `win.instance_impl`."""
    from . import instance_impl
    return instance_impl.claim()


def run(command=None):
    """Start the Windows app, or hand `command` to the copy already running."""
    lock = _claim_single_instance()
    if lock is None:
        # Another copy owns the UI, so hand the command over to it.
        _send_trigger(command or "settings")
        print("실행 중인 앱에 전달했습니다." if command
              else "이미 실행 중입니다. 설정을 엽니다.")
        return 0

    if command == "quit":
        return 0        # nothing was running; nothing to stop

    # Per-monitor DPI, and no rounding of the scale factor. Windows is
    # routinely set to 125% or 150%, and Qt's default is to round that to
    # the nearest integer — which on a 150% display draws everything a
    # third too large and then scales it down, so the lyrics come out soft.
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)

    app = QApplication(sys.argv)
    app.setApplicationName("Spotify Lyrics")
    app.setOrganizationName("SpotifyLyrics")
    app.setWindowIcon(icon_mod.app_icon())
    # Closing the settings window must not end the app: this lives in the
    # tray, and the window is a door into it rather than the app itself.
    app.setQuitOnLastWindowClosed(False)

    if not QSystemTrayIcon.isSystemTrayAvailable():
        # Without a tray there is no way back into the settings, so say so
        # rather than starting an app with no visible controls at all.
        QMessageBox.critical(
            None, "Spotify Lyrics",
            i18n.t("알림 영역을 사용할 수 없어 실행할 수 없습니다.",
                   "There is no notification area, so the app cannot run."))
        return 1

    tray = TrayApp(app)
    # These used to be dropped on a cold start: the command was consumed
    # deciding whether to hand off to a running copy, and then ignored by
    # the copy that actually started.
    if command in ("on", "off"):
        config.set("enabled", command == "on")
    elif command == "toggle":
        tray.toggle_overlay()
    elif command == "settings":
        tray.open_settings()
    elif command == "tutorial":
        tray.open_tour()

    code = app.exec()
    del lock          # held to here so a second copy cannot start behind us
    return code
