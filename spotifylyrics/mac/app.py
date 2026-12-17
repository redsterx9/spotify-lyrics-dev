"""Menu-bar controller: polls Spotify, fetches lyrics, drives the overlay."""

import os
import threading
import time

import objc
from AppKit import (
    NSAlert,
    NSAlertFirstButtonReturn,
    NSApp,
    NSWorkspace,
    NSApplication,
    NSApplicationActivationPolicyAccessory,
    NSApplicationActivationPolicyRegular,
    NSImage,
    NSMenu,
    NSMenuItem,
    NSStatusBar,
)
from Foundation import (NSDistributedNotificationCenter, NSObject, NSTimer,
                        NSURL)
from PyObjCTools import AppHelper

from ..core.config import TRIGGER_PATH, config
from .overlay import SLOT_COUNT, SLOT_CURRENT, Overlay
from .settings_window import SettingsWindow
from ..core import i18n, safety
from ..core import paths, updates
from .tutorial import TutorialWindow
from ..core import textproc
from . import backdrop_impl as backdrop
from . import sources

# Asking Spotify costs ~200ms of blocked main thread, so it happens on a
# worker and the UI interpolates the playhead between answers.
# Spotify broadcasts every change it makes, so asking it directly is now
# only a safety net: for the artwork URL, which the broadcast leaves out,
# and in case a notification is ever missed.
POLL_INTERVAL = 5.0
FRAME_INTERVAL = 0.1
UPDATE_INTERVAL = 60 * 60 * 24          # once a day is plenty
# Lines scroll; a line that slides onto a bright patch should not read the
# old brightness for over a second. Cheap enough now to look more often.
BACKDROP_INTERVAL = 0.6
TRIGGER_INTERVAL = 0.5
# Past this much disagreement we assume a seek rather than poll jitter.
SEEK_THRESHOLD = 1.0
DRIFT_CORRECTION = 0.08
# How often the menu bar is asked to re-read whether anything is wrong.
STATUS_INTERVAL = 2.0
# A track change wants its artwork now rather than in five seconds, so the
# poll speeds up until it arrives. It has to give up eventually: when the
# Apple Events permission is refused the answer never comes, and the loop
# used to spin an osascript every 0.4s for as long as the app was open.
ARTWORK_RETRIES = 6

# Where the two permissions this app needs are switched on.
PRIVACY_PANE = "x-apple.systempreferences:com.apple.preference.security"
AUTOMATION_URL = PRIVACY_PANE + "?Privacy_Automation"
SCREEN_URL = PRIVACY_PANE + "?Privacy_ScreenCapture"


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
        self.next_status = 0.0
        self.artwork_tries = 0
        self.trouble = None
        self.poke = threading.Event()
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

        centre = NSDistributedNotificationCenter.defaultCenter()
        centre.addObserver_selector_name_object_(
            self, "spotifyChanged:", sources.SPOTIFY_NOTIFICATION, None
        )
        # The Music app's broadcast leaves the playback position out, so it
        # cannot be believed the way Spotify's can. It is a knock on the
        # door: go and ask, now, instead of at the next five-second turn.
        centre.addObserver_selector_name_object_(
            self, "musicChanged:", sources.MUSIC_NOTIFICATION, None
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

    @safety.guard("음악 앱 알림")
    def musicChanged_(self, note):
        """Music changed something. Go and ask what."""
        self.poke.set()

    @safety.guard("Spotify 알림")
    def spotifyChanged_(self, note):
        """Spotify just told us what it is doing. Believe it immediately."""
        if sources.active_player() == "music":
            return
        state = sources.state_from_notification(note.userInfo() or {})
        if state is None:
            return
        # The broadcast has no artwork URL. Carry the one we already have
        # while the track is the same, and let the poll fetch a new one.
        previous = self.snapshot[0] if self.snapshot else None
        if previous and previous.get("name") == state["name"]:
            state["artwork"] = previous.get("artwork") or ""
        self.snapshot = (state, time.monotonic())
        if not state["artwork"]:
            self.artwork_stale = True
            self.artwork_tries = 0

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
        state = sources.get_player_state()
        if state is not None:
            self.snapshot = (state, time.monotonic())
            self.artwork_stale = False
            self.artwork_tries = 0
        elif self.snapshot and self.snapshot[0] is not None:
            # Spotify quit or stopped; the notification for that may not
            # arrive, so the poll is what notices.
            self.snapshot = (None, 0.0)
        # A track change needs its artwork now, not in five seconds — but
        # only for a few turns. Without the count, a refused permission
        # meant the answer never arrived and this asked forever.
        hurry = self.artwork_stale and self.artwork_tries < ARTWORK_RETRIES
        if hurry:
            self.artwork_tries += 1
        # Interruptible, so a Music notification does not wait out the turn.
        self.poke.wait(0.4 if hurry else POLL_INTERVAL)
        self.poke.clear()

    @objc.python_method
    def _build_status_item(self):
        item = NSStatusBar.systemStatusBar().statusItemWithLength_(-1)
        self.status_item = item
        item.button().setTitle_("♪")

        menu = NSMenu.alloc().init()

        # Sits at the top and stays hidden until something is actually
        # wrong. A fault the listener cannot see is a fault they cannot fix,
        # and the one that stops this app dead — a refused Apple Events
        # permission — used to live only in a log file.
        fault = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "", "openPrivacy:", ""
        )
        fault.setTarget_(self)
        fault.setHidden_(True)
        menu.addItem_(fault)
        self.fault_item = fault

        fault_gap = NSMenuItem.separatorItem()
        fault_gap.setHidden_(True)
        menu.addItem_(fault_gap)
        self.fault_gap = fault_gap

        toggle = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "", "toggleOverlay:", ""
        )
        toggle.setTarget_(self)
        menu.addItem_(toggle)
        self.toggle_item = toggle

        settings_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "", "openSettings:", ","
        )
        settings_item.setTarget_(self)
        menu.addItem_(settings_item)
        self.settings_item = settings_item

        tour_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "", "openTutorial:", ""
        )
        tour_item.setTarget_(self)
        menu.addItem_(tour_item)
        self.tour_item = tour_item

        menu.addItem_(NSMenuItem.separatorItem())
        quit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "", "quitApp:", "q"
        )
        quit_item.setTarget_(self)
        menu.addItem_(quit_item)
        self.quit_item = quit_item

        item.setMenu_(menu)
        self._relabel_menu()
        self._sync_toggle_title()
        self._sync_status(force=True)
        self._apply_menu_icon()

    @objc.python_method
    def _apply_menu_icon(self):
        """Show or hide the ♪ without taking the menu apart.

        `setVisible_` is what the system itself uses when an icon is dragged
        out of the menu bar: the item keeps existing, so the fault reporting
        and the language relabelling can go on writing to it. Removing it
        from the status bar would hand back a dead object instead.

        With the ♪ gone, opening the app again is the way back to settings —
        `applicationShouldHandleReopen:` and the trigger file both land on
        the settings window.
        """
        self.status_item.setVisible_(bool(config.get("show_menu_icon")))

    @objc.python_method
    def _relabel_menu(self):
        """Write the menu in whatever language the interface speaks.

        These were spelled out in Korean at build time, so the English
        interface still dropped into Korean the moment anybody clicked the
        one control that is always on screen.
        """
        self.status_item.button().setToolTip_(
            i18n.t("Spotify 가사 오버레이", "Spotify Lyrics Overlay")
        )
        self.settings_item.setTitle_(i18n.t("설정...", "Settings…"))
        self.tour_item.setTitle_(i18n.t("둘러보기", "Take the tour"))
        self.quit_item.setTitle_(i18n.t("종료", "Quit"))
        self._sync_toggle_title()

    @objc.python_method
    def _sync_toggle_title(self):
        """Say which way the switch goes, and tick it.

        The title used to read "오버레이 켜기" whether the overlay was on or
        off; only the checkmark moved. Naming the action outright means the
        item reads correctly even where the tick is easy to miss.
        """
        on = config.get("enabled")
        self.toggle_item.setTitle_(
            i18n.t("가사 숨기기", "Hide lyrics") if on
            else i18n.t("가사 보이기", "Show lyrics")
        )
        self.toggle_item.setState_(1 if on else 0)

    @objc.python_method
    def _sync_status(self, force=False):
        """Put whatever is wrong into the menu bar, or take it back out."""
        trouble = self._trouble()
        if trouble == self.trouble and not force:
            return
        self.trouble = trouble

        button = self.status_item.button()
        symbol = "music.note.list" if trouble is None else "exclamationmark.triangle"
        icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            symbol, i18n.t("가사 오버레이", "Lyrics overlay")
        )
        if icon is not None:
            icon.setTemplate_(True)
            button.setImage_(icon)
            button.setTitle_("")
        else:
            button.setTitle_("♪" if trouble is None else "⚠")

        self.fault_item.setHidden_(trouble is None)
        self.fault_gap.setHidden_(trouble is None)
        if trouble is not None:
            self.fault_item.setTitle_(trouble["menu"])
            self.fault_item.setRepresentedObject_(trouble["url"])

    @objc.python_method
    def _trouble(self):
        """The one fault worth interrupting somebody over, or None.

        Ordered by how much it costs: no playback state means no lyrics at
        all, so it comes first. A missing screen-recording permission only
        costs the colour adapting to the desktop, so it waits its turn.
        """
        if sources.player_running() and sources.last_state_error() is not None:
            app = ("음악" if sources.active_player() == "music" else "Spotify")
            app_en = ("Music" if sources.active_player() == "music"
                      else "Spotify")
            return {
                "line": i18n.t(f"{app} 제어 권한이 필요합니다",
                               f"{app_en} has not allowed control"),
                "detail": i18n.t("메뉴 막대 ♪ 에서 열 수 있습니다",
                                 "Open it from the ♪ in the menu bar"),
                "menu": i18n.t(f"⚠︎ {app} 제어 권한 열기…",
                               f"⚠︎ Allow control of {app_en}…"),
                "url": AUTOMATION_URL,
            }
        if config.get("adaptive_contrast") and not backdrop.can_capture():
            return {
                "line": None,      # not worth taking over the lyrics for
                "detail": None,
                "menu": i18n.t("⚠︎ 화면 기록 권한 열기…",
                               "⚠︎ Allow screen recording…"),
                "url": SCREEN_URL,
            }
        return None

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

    def applicationDidResignActive_(self, notification):
        """Settings is something you open, change and are done with.

        Clicking away is as good as closing it — the window used to sit
        there beside the lyrics until it was dismissed by hand. The ♪ in the
        menu bar brings it back with every tab and scroll position intact.
        The tour goes the same way, with its own exception for the
        permissions page.
        """
        for window in (getattr(self, "settings", None),
                       getattr(self, "tutorial", None)):
            if window is not None:
                window.hide()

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

    def openPrivacy_(self, sender):
        """Take the listener straight to the switch they have to flip."""
        url = sender.representedObject() if sender is not None else None
        if not url:
            return
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(url))

    def quitApp_(self, sender):
        AppHelper.stopEventLoop()

    @objc.python_method
    def _on_config_change(self, key):
        self._sync_toggle_title()
        # `None` means a reset: every key at once.
        if key in (None, "ui_language"):
            self._relabel_menu()
        if key in (None, "ui_language", "adaptive_contrast"):
            self._sync_status(force=True)
        if key in (None, "show_dock_icon"):
            self._apply_activation_policy()
        if key in (None, "show_menu_icon"):
            self._apply_menu_icon()
        if key in (None, "player"):
            self.snapshot = None
            self.poke.set()
        if key in (None, "translate_enabled", "romanize_enabled",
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

        if now >= self.next_status:
            self.next_status = now + STATUS_INTERVAL
            self._sync_status()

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
                self.overlay.hide()
            return

        taken_at = snapshot[1]
        if not state["playing"]:
            self.overlay.hide()
            return

        key = (state["artist"], state["name"])
        if key != self.current_key:
            self.current_key = key
            # The settings window names the song whose timing it is moving.
            sources.set_now_playing(key)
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
                [text for _, text in body], _sub_lines(self.entry, len(body))
            )
        self.overlay.set_tempo(self.entry.get("bpm") if self.entry else None)
        self._update_backdrop(state)
        self._render(state)
        self.overlay.show()

    @objc.python_method
    def _render_card(self, state, entry):
        """What to show when a song has no lyrics.

        This used to be the track name and artist joined by an em dash and
        set at the full lyric size — the biggest thing the overlay can
        draw, saying the least. Somebody reasonably read it as the credits
        having gone wrong.

        It is a small card instead: the title in the album's colours, the
        artist and the reason under it in the flat credit tone. Same shapes
        the credit roll uses at the end of every song, so the overlay is
        recognisably still itself while it has nothing to sing.
        """
        if self.current_key in self.in_flight or entry is None:
            note = i18n.t("가사를 찾는 중...", "Looking for lyrics…")
        elif entry["plain_only"]:
            note = i18n.t("싱크 가사 없음", "No time-synced lyrics")
        else:
            note = i18n.t("가사 없음", "No lyrics found")

        title = f'♪ {state["name"]}'
        artist = state["artist"]
        album = state.get("album") or ""
        under = f"{artist} · {album}" if album and album != state["name"] else artist

        # Still the whole content, so still what the window is cut to.
        self.overlay.set_sub_kinds([])
        self.overlay.set_track_lines([title, under, note])
        rows = [{} for _ in range(SLOT_COUNT)]
        rows[SLOT_CURRENT] = {"lyric": title, "muted": True}
        rows[SLOT_CURRENT + 1] = {"lyric": under, "credit": True}
        rows[SLOT_CURRENT - 1] = {"lyric": note, "credit": True}
        self.overlay.show_rows(("__nolyrics__", title, note), rows)
        self.overlay.show()

    @objc.python_method
    def _show_message(self, line, detail):
        """Say something in the overlay's own voice, where the words go."""
        self.overlay.set_sub_kinds([])
        self.overlay.set_track_lines([line, detail])
        rows = [{} for _ in range(SLOT_COUNT)]
        rows[SLOT_CURRENT] = {"lyric": line}
        rows[SLOT_CURRENT + 1] = {"lyric": detail}
        self.overlay.show_rows(("__message__", line), rows)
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
            self._render_card(state, entry)
            return

        # Every LRC upload carries its own lead or lag, so the dial that
        # lines it up belongs to the song and not to the listener. One
        # answer for everything meant fixing one track broke the next.
        pos = state["position"] + config.sync_offset_for(self.current_key)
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

        self.overlay.show_rows(idx, rows)


def _body_lines(entry):
    """The song's own lyrics, without the credit roll on the end."""
    lines = entry["lines"]
    return lines[:entry.get("credit_from", len(lines))]


def _sub_lines(entry, count):
    """Every pronunciation and translation the song will draw.

    Written out rather than folded into one comprehension: the version that
    lived inline walked `for i, _ in body`, which unpacks (timestamp, text)
    and so indexed the lists with a float. That raised inside the render
    tick, `safety.guard` swallowed it, and the whole tick stopped short of
    drawing anything — for exactly the songs that have a translation, which
    is to say the songs this app exists for.
    """
    if not entry:
        return []
    out = []
    for kind in ("rom", "trans"):
        values = entry.get(kind)
        if not values:
            continue
        out.extend(values[i] for i in range(min(count, len(values))))
    return out


def _claim_single_instance():
    """One copy of the app at a time — see `mac.instance_impl`."""
    from . import instance_impl
    return instance_impl.claim()


def _send_trigger(command):
    paths.ensure(TRIGGER_PATH)
    with open(TRIGGER_PATH, "w", encoding="utf-8") as fh:
        fh.write(command)


def run(command=None):
    """Start the Mac app, or hand `command` to the copy already running.

    The argument parsing that used to live here moved up to
    `spotifylyrics.app`, because it is the same set of commands with the
    same meanings on either system and there was no reason for two copies
    of it to drift.
    """
    lock = _claim_single_instance()
    if lock is None:
        # Another copy owns the UI, so hand the command over to it.
        _send_trigger(command or "settings")
        print("실행 중인 앱에 전달했습니다." if command
              else "이미 실행 중입니다. 설정을 엽니다.")
        return 0

    if command == "quit":
        return 0        # nothing was running; nothing to stop

    NSApplication.sharedApplication()
    controller = AppController.alloc().init()
    controller.setup()
    # These used to be dropped on a cold start: the command was consumed
    # deciding whether to hand off to a running copy, and then ignored by
    # the copy that actually started.
    if command in ("on", "off"):
        config.set("enabled", command == "on")
    elif command == "toggle":
        controller.toggleOverlay_(None)
    elif command == "settings":
        controller.openSettings_(None)
    elif command == "tutorial":
        controller.openTutorial_(None)
    AppHelper.runEventLoop()
    # Held to the end of the process so a second copy cannot start behind us.
    del lock
    return 0
