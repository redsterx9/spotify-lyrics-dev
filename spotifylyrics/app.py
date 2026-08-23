"""Menu-bar controller: polls Spotify, fetches lyrics, drives the overlay."""

import os
import threading
import time

import objc
from AppKit import (
    NSAlert,
    NSAlertFirstButtonReturn,
    NSApp,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSApplicationActivationPolicyRegular,
    NSImage,
    NSMenu,
    NSMenuItem,
    NSStatusBar,
)
from Foundation import NSDistributedNotificationCenter, NSObject, NSTimer
from PyObjCTools import AppHelper

from .config import TRIGGER_PATH, config
from .overlay import SLOT_COUNT, SLOT_CURRENT, Overlay
from .settings_window import SettingsWindow
from . import i18n, safety, updates
from .tutorial import TutorialWindow
from . import backdrop, sources, textproc

# Asking Spotify costs ~200ms of blocked main thread, so it happens on a
# worker and the UI interpolates the playhead between answers.
# Spotify broadcasts every change it makes, so asking it directly is now
# only a safety net: for the artwork URL, which the broadcast leaves out,
# and in case a notification is ever missed.
POLL_INTERVAL = 5.0
FRAME_INTERVAL = 0.1
SPOTIFY_NOTIFICATION = "com.spotify.client.PlaybackStateChanged"
UPDATE_INTERVAL = 60 * 60 * 24          # once a day is plenty
# Lines scroll; a line that slides onto a bright patch should not read the
# old brightness for over a second. Cheap enough now to look more often.
BACKDROP_INTERVAL = 0.6
TRIGGER_INTERVAL = 0.5
# Past this much disagreement we assume a seek rather than poll jitter.
SEEK_THRESHOLD = 1.0
DRIFT_CORRECTION = 0.08


class AppController(NSObject):
    def init(self):
        self = objc.super(AppController, self).init()
        if self is None:
            return None
        self.cache = {}
        self.in_flight = set()
        self.current_key = None
        self.entry = None
        self.dark_flags = None
        self.pending_levels = None
        self.sampling = False
        self.snapshot = None
        self.artwork_stale = False
        self.next_backdrop = 0.0
        self.next_trigger = 0.0
        self.play_pos = None
        self.last_frame = None
        self.pending_tutorial = False
        self.demo = False
        return self

    def setup(self):
        # Before anything reads a language setting.
        config.resolve_language(i18n.reading_language())
        self._apply_activation_policy()
        NSApp.setDelegate_(self)
        self.overlay = Overlay.alloc().init()
        self.settings = SettingsWindow.alloc().init()
        self.tutorial = TutorialWindow.alloc().init()
        self.tutorial.attach(self.overlay, self._set_demo)
        self._build_status_item()
        config.subscribe(self._on_config_change)

        # Showing it here would order the window before the run loop exists,
        # so it never composites; the first tick is the earliest safe moment.
        self.pending_tutorial = not config.get("tutorial_seen")

        NSDistributedNotificationCenter.defaultCenter(
        ).addObserver_selector_name_object_(
            self, "spotifyChanged:", SPOTIFY_NOTIFICATION, None
        )
        threading.Thread(target=self._poll_loop, daemon=True).start()
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            FRAME_INTERVAL, self, "tick:", None, True
        )
        # Not at launch — the first seconds belong to getting lyrics up.
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            UPDATE_INTERVAL, self, "checkUpdates:", None, True
        )
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            20.0, self, "firstUpdateCheck:", None, False
        )

    def firstUpdateCheck_(self, timer):
        self.checkUpdates_(timer)

    @safety.guard("업데이트 확인")
    def checkUpdates_(self, timer):
        """Look for a new build, on a worker so nothing waits on the network."""
        def worker():
            release = updates.check()
            if release is None:
                return
            if release.get("version") == config.get("update_skipped"):
                return
            AppHelper.callAfter(self._offer_update, release)

        threading.Thread(target=worker, daemon=True).start()

    @objc.python_method
    @safety.guard("업데이트 안내")
    def _offer_update(self, release):
        notes = (release.get("notes") or {}).get(i18n.ui_language(), "")
        alert = NSAlert.alloc().init()
        alert.setMessageText_(i18n.t(
            f"새 버전 {release['version']} 이 나왔습니다",
            f"Version {release['version']} is available",
        ))
        alert.setInformativeText_(notes or i18n.t(
            "지금 받아서 다시 열까요?", "Download it and reopen?"))
        alert.addButtonWithTitle_(i18n.t("업데이트", "Update"))
        alert.addButtonWithTitle_(i18n.t("나중에", "Later"))
        alert.addButtonWithTitle_(i18n.t("이 버전 건너뛰기", "Skip this one"))
        choice = alert.runModal()
        if choice == NSAlertFirstButtonReturn:
            self._install_update(release)
        elif choice == NSAlertFirstButtonReturn + 2:
            config.set("update_skipped", release.get("version", ""))

    @objc.python_method
    def _install_update(self, release):
        def worker():
            staged = updates.download_and_stage(release)
            AppHelper.callAfter(self._finish_update, staged)

        threading.Thread(target=worker, daemon=True).start()

    @objc.python_method
    def _finish_update(self, staged):
        if staged and updates.install(staged):
            AppHelper.stopEventLoop()
            return
        alert = NSAlert.alloc().init()
        alert.setMessageText_(i18n.t("업데이트하지 못했습니다",
                                     "The update could not be installed"))
        alert.setInformativeText_(i18n.t(
            "받은 파일이 올바르게 서명되지 않았거나 내려받지 못했습니다. "
            "자세한 내용은 ~/Library/Logs/SpotifyLyrics.log 에 있습니다.",
            "The download failed or was not signed by the same developer. "
            "See ~/Library/Logs/SpotifyLyrics.log for details."))
        alert.runModal()

    @safety.guard("Spotify 알림")
    def spotifyChanged_(self, note):
        """Spotify just told us what it is doing. Believe it immediately."""
        state = sources.state_from_notification(note.userInfo() or {})
        if state is None:
            return
        # The broadcast has no artwork URL. Carry the one we already have
        # while the track is the same, and let the poll fetch a new one.
        previous = self.snapshot[0] if self.snapshot else None
        if previous and previous.get("name") == state["name"]:
            state["artwork"] = previous.get("artwork") or ""
        self.snapshot = (state, time.monotonic())
        self.artwork_stale = not state["artwork"]

    @objc.python_method
    def _poll_loop(self):
        while True:
            self._poll_once()

    @safety.guard("Spotify 상태 조회")
    def _poll_once(self):
        """One turn of the poll.

        An exception here used to end the thread outright, and from then on
        nothing noticed a new song — the overlay just kept showing the last
        one. Guarded, a bad turn costs one poll.
        """
        state = sources.get_spotify_state()
        if state is not None:
            self.snapshot = (state, time.monotonic())
            self.artwork_stale = False
        elif self.snapshot and self.snapshot[0] is not None:
            # Spotify quit or stopped; the notification for that may not
            # arrive, so the poll is what notices.
            self.snapshot = (None, 0.0)
        # A track change needs its artwork now, not in five seconds.
        time.sleep(0.4 if self.artwork_stale else POLL_INTERVAL)

    @objc.python_method
    def _build_status_item(self):
        item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
        button = item.button()
        icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            "music.note.list", "가사 오버레이"
        )
        if icon is not None:
            icon.setTemplate_(True)
            button.setImage_(icon)
        else:
            button.setTitle_("♪")
        button.setToolTip_("Spotify 가사 오버레이")

        menu = NSMenu.alloc().init()
        toggle = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "오버레이 켜기", "toggleOverlay:", ""
        )
        toggle.setTarget_(self)
        menu.addItem_(toggle)
        self.toggle_item = toggle

        settings_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "설정...", "openSettings:", ","
        )
        settings_item.setTarget_(self)
        menu.addItem_(settings_item)

        tour_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "둘러보기", "openTutorial:", ""
        )
        tour_item.setTarget_(self)
        menu.addItem_(tour_item)

        menu.addItem_(NSMenuItem.separatorItem())
        quit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "종료", "quitApp:", "q"
        )
        quit_item.setTarget_(self)
        menu.addItem_(quit_item)

        item.setMenu_(menu)
        self.status_item = item
        self._sync_toggle_title()

    @objc.python_method
    def _sync_toggle_title(self):
        self.toggle_item.setState_(1 if config.get("enabled") else 0)

    @objc.python_method
    def _apply_activation_policy(self):
        # A Dock icon is the fallback route to settings when the menu bar is
        # full and macOS gives our status item no room.
        NSApp.setActivationPolicy_(
            NSApplicationActivationPolicyRegular
            if config.get("show_dock_icon")
            else NSApplicationActivationPolicyAccessory
        )

    def applicationShouldHandleReopen_hasVisibleWindows_(self, app, has_windows):
        self.openSettings_(None)
        return True

    @objc.python_method
    def _check_trigger(self):
        """Act on a command left by a second launch of the app."""
        try:
            with open(TRIGGER_PATH, encoding="utf-8") as fh:
                command = fh.read().strip()
            os.remove(TRIGGER_PATH)
        except OSError:
            return

        if command == "settings":
            self.openSettings_(None)
        elif command == "toggle":
            self.toggleOverlay_(None)
        elif command in ("on", "off"):
            # Explicit beats toggle: a second process cannot see which way
            # the running copy is currently set.
            config.set("enabled", command == "on")
        elif command == "tutorial":
            self.openTutorial_(None)
        elif command == "quit":
            self.quitApp_(None)

    # -------------------------------------------------------------- actions

    def toggleOverlay_(self, sender):
        config.set("enabled", not config.get("enabled"))

    def openSettings_(self, sender):
        self.settings.show_(sender)

    def openTutorial_(self, sender):
        self.tutorial.show_(sender)

    def quitApp_(self, sender):
        AppHelper.stopEventLoop()

    @objc.python_method
    def _on_config_change(self, key):
        self._sync_toggle_title()
        if key == "show_dock_icon":
            self._apply_activation_policy()
        if key in ("translate_enabled", "romanize_enabled",
                   "target_lang", "skip_langs", "show_credits"):
            # These change what we need to have fetched, so start over.
            self.cache.clear()
            self.current_key = None
            self.entry = None

    # ----------------------------------------------------------------- loop

    @safety.guard("메인 틱")
    def tick_(self, timer):
        now = time.monotonic()
        if self.pending_tutorial:
            self.pending_tutorial = False
            self.tutorial.show_(None)

        if now >= self.next_trigger:
            self.next_trigger = now + TRIGGER_INTERVAL
            self._check_trigger()

        if not config.get("enabled"):
            self.overlay.hide()
            return

        if self.demo:
            # The tour supplies the words; the overlay still has to read the
            # desktop behind it. Colour runs on the overlay's own timer.
            self.last_frame = now
            self._update_backdrop({"artwork": ""})
            return

        snapshot = self.snapshot
        if snapshot is None:
            return  # first poll has not answered yet

        state, taken_at = snapshot
        if state is None or not state["playing"]:
            self.overlay.hide()
            return

        key = (state["artist"], state["name"])
        if key != self.current_key:
            self.current_key = key
            self.entry = None
            self.play_pos = None
            if key not in self.cache:
                self._fetch_async(key, state)

        # Measure the frame before _playhead consumes it — it moves the
        # timestamp forward, which would leave nothing for the flow to use.
        elapsed = now - (self.last_frame or now)
        state = dict(state, position=self._playhead(state, now, elapsed, taken_at))

        self.entry = self.cache.get(key)
        # Credits are measured out of the picture: they are the longest
        # lines in many songs, and sizing the window to them stretched it
        # far past anything the lyrics needed. They wrap instead.
        body = _body_lines(self.entry) if self.entry else []
        # With no lyrics the overlay still draws something — the track name,
        # and a note under it — and _render sizes the window to those. Calling
        # in with an empty list here would fight it for the width every tick.
        if body:
            # The sub-lines have to be measured with the rest or the window
            # is cut too narrow for them and they lose their tails.
            self.overlay.set_track_lines(
                [text for _, text in body],
                [self.entry[kind][i]
                 for kind in ("rom", "trans")
                 if self.entry and self.entry.get(kind)
                 for i, _ in body
                 if i < len(self.entry[kind])],
            )
        self.overlay.set_tempo(self.entry.get("bpm") if self.entry else None)
        self._update_backdrop(state)
        self._render(state)
        self.overlay.show()

    @objc.python_method
    def _set_demo(self, on):
        """While the tour drives the HUD, stop feeding it real playback."""
        self.demo = on
        if not on:
            self.current_key = None  # force a fresh render from real state

    @objc.python_method
    def _playhead(self, state, now, elapsed, taken_at):
        """A steady playhead built from the clock, nudged toward Spotify.

        Taking each poll at face value lets the position jitter by a few
        tenths, which skips or repeats a line and makes the scroll stutter.
        """
        target = state["position"] + (now - taken_at)
        self.last_frame = now

        if self.play_pos is None or abs(target - self.play_pos) > SEEK_THRESHOLD:
            self.play_pos = target  # first frame, or a real seek
        else:
            self.play_pos += elapsed + (target - self.play_pos) * DRIFT_CORRECTION
        return self.play_pos

    @objc.python_method
    def _update_backdrop(self, state):
        """Re-read the screen behind each lyric line every so often.

        Reading pixels is far too slow for the render tick, so a worker does
        it and the result is folded in whenever it arrives.
        """
        album = state.get("artwork") or None

        if not config.get("adaptive_contrast"):
            self.overlay.set_backdrop([True] * SLOT_COUNT, album)
            return

        levels = self.pending_levels
        if levels is not None:
            self.pending_levels = None
            flags = list(self.dark_flags or [True] * SLOT_COUNT)
            for i, level in enumerate(levels):
                if level is None:
                    continue
                # Hysteresis keeps a line from flapping at the midpoint.
                if flags[i] and level > 0.58:
                    flags[i] = False
                elif not flags[i] and level < 0.42:
                    flags[i] = True
            self.dark_flags = flags

        now = time.monotonic()
        if now >= self.next_backdrop and not self.sampling:
            self.next_backdrop = now + BACKDROP_INTERVAL
            self._start_sample()

        self.overlay.set_backdrop(self.dark_flags or [True] * SLOT_COUNT, album)

    @objc.python_method
    def _start_sample(self):
        # View geometry has to be read here on the main thread; the capture
        # and the pixel maths are safe to hand off.
        request = backdrop.request_for(self.overlay.window)
        if request is None:
            return
        rects = [
            None if r is None
            else (r.origin.x, r.origin.y, r.size.width, r.size.height)
            for r in self.overlay.text_rects()
        ]
        self.sampling = True

        @safety.guard("배경 밝기 읽기")
        def sample():
            self.pending_levels = backdrop.sample(request, rects)

        def worker():
            try:
                sample()
            finally:
                self.sampling = False

        threading.Thread(target=worker, daemon=True).start()

    @objc.python_method
    def _fetch_async(self, key, state):
        if key in self.in_flight:
            return
        self.in_flight.add(key)

        @safety.guard("가사 받아오기")
        def worker():
            lines, plain_only, credit_from, alternates = sources.fetch_lyrics(
                state["artist"], state["name"], state["album"], state["duration"],
                show_credits=config.get("show_credits"),
                credit_lang=config.get("target_lang"),
            )
            # Publish the lyrics right away; the extras land a moment later.
            entry = {"lines": lines, "plain_only": plain_only,
                     "credit_from": credit_from,
                     "trans": None, "rom": None, "bpm": None}
            self.cache[key] = entry
            self.in_flight.discard(key)

            if not lines:
                return
            texts = [text for _, text in lines]
            lang = textproc.detect_language(texts)

            rom = None
            known = set(config.get("skip_langs"))
            if config.get("romanize_enabled") and lang not in known:
                rom = textproc.romanize_lines(texts, lang)

            # A bilingual file's second language is a person's translation.
            # Where it is the language we want, it beats anything a machine
            # will produce, so it is used as-is.
            alt = list(alternates) + [""] * (len(lines) - len(alternates))
            supplied = [t for t in alt if t.strip()]
            alt_lang = textproc.detect_language(supplied) if supplied else None

            trans = None
            if config.get("translate_enabled") and lang not in config.get("skip_langs"):
                target = config.get("target_lang")
                if lang != target:
                    if alt_lang == target:
                        trans = alt
                    else:
                        trans = textproc.translate_lines(
                            texts, target, set(config.get("skip_langs")),
                            model=config.get("translate_model") or None,
                        )
                    if not any(t.strip() for t in trans):
                        trans = None

            entry = dict(entry, trans=trans, rom=rom)
            self.cache[key] = entry

            if config.get("gradient_flow_bpm"):
                bpm = sources.fetch_bpm(
                    state["artist"], state["name"], state["duration"]
                )
                if bpm:
                    self.cache[key] = dict(entry, bpm=bpm)

        threading.Thread(target=worker, daemon=True).start()

    @objc.python_method
    def _render(self, state):
        entry = self.entry
        lines = entry["lines"] if entry else []

        kinds = []
        if entry:
            if entry["rom"]:
                kinds.append("rom")
            if entry["trans"]:
                kinds.append("trans")
        self.overlay.set_sub_kinds(kinds)

        if not lines:
            if self.current_key in self.in_flight or entry is None:
                note = "가사를 찾는 중..."
            elif entry["plain_only"]:
                note = "싱크 가사 없음"
            else:
                note = "가사 없음"
            title = f'{state["name"]} — {state["artist"]}'
            # These two lines are the whole content right now, so they are
            # what the window has to fit. Without this it kept whatever width
            # the lyrics had asked for — the minimum, on a fresh start — and
            # a long track name was simply cut off under a full-width pill.
            self.overlay.set_track_lines([title, note])
            rows = [{} for _ in range(SLOT_COUNT)]
            rows[SLOT_CURRENT] = {"lyric": title}
            rows[SLOT_CURRENT + 1] = {"lyric": note}
            self.overlay.render(("__nolyrics__", note), rows)
            return

        # Every LRC upload carries its own lead or lag; this is the dial that
        # lets a listener line it up with what they are hearing.
        pos = state["position"] + float(config.get("sync_offset"))
        idx = -1
        for i, (t, _) in enumerate(lines):
            if t <= pos:
                idx = i
            else:
                break

        credit_from = entry.get("credit_from", len(lines))
        rows = []
        for slot in range(SLOT_COUNT):
            i = idx - SLOT_CURRENT + slot
            row = {"lyric": lines[i][1] if 0 <= i < len(lines) else ""}
            row["credit"] = 0 <= i < len(lines) and i >= credit_from
            for kind in ("rom", "trans"):
                values = entry[kind]
                row[kind] = values[i] if values and 0 <= i < len(values) else ""
            rows.append(row)

        self.overlay.render(idx, rows)


def _body_lines(entry):
    """The song's own lyrics, without the credit roll on the end."""
    lines = entry["lines"]
    return lines[:entry.get("credit_from", len(lines))]


def _claim_single_instance():
    """Hold an exclusive lock so a second copy exits instead of double-drawing.

    The lock is released by the OS when the process dies, so a crash cannot
    leave the app permanently unstartable.
    """
    import fcntl
    import tempfile

    path = os.path.join(tempfile.gettempdir(), "spotify-lyrics-overlay.lock")
    handle = open(path, "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return None
    return handle


def _send_trigger(command):
    os.makedirs(os.path.dirname(TRIGGER_PATH), exist_ok=True)
    with open(TRIGGER_PATH, "w", encoding="utf-8") as fh:
        fh.write(command)


def main(argv=None):
    argv = list(argv or [])
    if "--settings" in argv:
        command = "settings"
    elif "--on" in argv:
        command = "on"
    elif "--off" in argv:
        command = "off"
    elif "--toggle" in argv:
        command = "toggle"
    elif "--quit" in argv:
        command = "quit"
    elif "--tutorial" in argv:
        command = "tutorial"
    elif "--doctor" in argv:
        # Runs on its own, without the lock: the point is to look at a
        # machine where the app is misbehaving, possibly while it runs.
        from . import doctor
        doctor.run()
        return
    else:
        command = None

    lock = _claim_single_instance()
    if lock is None:
        # Another copy owns the UI, so hand the command over to it.
        _send_trigger(command or "settings")
        print("실행 중인 앱에 전달했습니다." if command else "이미 실행 중입니다. 설정을 엽니다.")
        return

    NSApplication.sharedApplication()
    controller = AppController.alloc().init()
    controller.setup()
    if command == "settings":
        controller.openSettings_(None)
    elif command == "quit":
        return
    AppHelper.runEventLoop()
