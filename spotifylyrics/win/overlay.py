"""The floating, click-through lyrics HUD, on Windows.

The counterpart of `mac/overlay.py`, and it draws the same picture from the
same numbers: `core.geometry` owns every proportion, `core.motion` owns
every curve, `core.colors` owns every colour. What is different is
everything below that — how a window is made to float over other people's
work without ever taking focus, and how glyphs get filled with a gradient.

One structural difference is worth knowing about. The Mac builds a stack of
five text fields and lets AppKit lay them out; here the whole HUD is a
single widget that paints itself. Not for the sake of being different: the
words have to be filled with a gradient, which means they have to be
outlines rather than label text, and once you are drawing outlines a stack
of labels buys nothing and costs a layout pass per frame. It also means the
scroll animation moves numbers rather than views, which is what makes it
affordable at 60 frames a second.
"""

import time

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (QColor, QGuiApplication, QImage, QPainter,
                           QPainterPath)
from PySide6.QtWidgets import QWidget

from ..core import geometry, motion as motion_mod, safety
from ..core.config import config
from ..core.geometry import (
    BOTTOM_PAD,
    CREDIT_MEASURE_CAP,
    FIELD_INSET,
    FLOW_FPS,
    FLOW_ROUND,
    GLASS_OPTICAL_LIFT,
    GLASS_PAD_X,
    GLASS_PAD_Y,
    LINE_GAP,
    MAX_SCROLL_STEP,
    PLATE_ALPHA,
    PLATE_WHITE,
    QUIET_ROW_EVERY,
    REASSERT_INTERVAL,
    SIDE_PAD,
    SLOT_ALPHA,
    SLOT_COUNT,
    SLOT_CURRENT,
    SLOT_SCALE,
    SUB_KINDS,
    TEXT_SHADOW_BLUR,
)
from . import backdrop_impl, glass, painting, text as text_mod

# The scroll runs on its own timer at the display's own rate; the colour
# runs at FLOW_FPS, which is slower on purpose. Two clocks, because a
# colour that only moved when a line moved would sit still through a verse.
SCROLL_FPS = 60.0

# Windows draws no shadow behind a lyric when there is a pane under it, the
# same as the Mac; without one the words get a soft halo in the opposite
# tone so they survive a busy desktop. Qt has no text shadow attribute, so
# it is drawn as offset copies of the same outline — cheap at these sizes,
# and the only way to put a halo behind filled glyphs.
SHADOW_STEPS = 3


class Overlay(QWidget):
    def __init__(self):
        super().__init__(None)
        self.sub_kinds = ()
        self.rows = []
        self.dark_flags = [True] * SLOT_COUNT
        self.album_url = None
        self.flow_phase = 0.0
        self.flow_exact = 0.0
        self.bpm = None
        self.last_idx = "__unset__"
        self.last_signature = None
        self.track_texts = ()
        self.track_subs = ()
        self.track_extent = 0.0
        self.layout_pos = []
        self.row_boxes = []
        self.pills = []
        self._offsets = [0.0] * SLOT_COUNT
        self._paths = None
        self._ink = None
        self._scroll_started = 0.0
        self._flow_last = None
        self._frame_no = 0
        self._last_assert = 0.0
        self._width = geometry.MIN_WIDTH

        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            # `Tool` keeps it out of the taskbar and out of Alt-Tab, which
            # is what a Mac non-activating panel does by being a panel.
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
            # Clicks pass straight through to whatever is underneath. This
            # is the whole promise of the overlay and the reason it can sit
            # over somebody's work without being in the way.
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        # Nothing here is ever clicked, so nothing here should be hit-tested.
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self.pane = _GlassPane()
        self._sized = False

        self._flow_timer = QTimer(self)
        self._flow_timer.timeout.connect(self._flow_tick)
        self._flow_timer.start(int(1000 / FLOW_FPS))

        self._scroll_timer = QTimer(self)
        self._scroll_timer.timeout.connect(self._scroll_tick)

        config.subscribe(self._on_config_change)
        self._resize_window()

    # ------------------------------------------------------------ placement

    def _screen(self):
        """Which display the overlay belongs on, held still.

        The default is the primary display, which is the one most people
        mean by "the main one" and the counterpart of the Mac following the
        menu bar; a name in the settings pins it to that display instead.
        A display that has since been unplugged falls back rather than
        leaving the window on coordinates that no longer exist.
        """
        wanted = config.get("screen")
        if wanted:
            for screen in QGuiApplication.screens():
                if screen.name() == wanted:
                    return screen
        return QGuiApplication.primaryScreen()

    def _work_area(self):
        """The usable part of the screen, in Qt's top-left coordinates.

        `availableGeometry` is what is left after the taskbar, which is the
        same question the Mac asks of `visibleFrame` about the menu bar and
        the Dock. Converted to a bottom-left origin so the shared placement
        maths in `core.geometry` can be used unchanged.
        """
        screen = self._screen()
        if screen is None:
            return (0, 0, 1280, 720), 0
        area = screen.availableGeometry()
        return (area.x(), area.y(), area.width(), area.height()), area

    def _target_width(self):
        area, _ = self._work_area()
        return geometry.target_width(self.track_extent, area[2],
                                     config.get("margin_right"))

    def _extend_overflows(self):
        area, _ = self._work_area()
        return geometry.extend_overflows(self.track_extent, area[2],
                                         config.get("margin_right"))

    def _metrics(self):
        """Window geometry, sized for the worst case a row can grow to.

        Rows themselves take only the height their own words need — but the
        window has to stay put, so it is cut for the tallest arrangement and
        the playing line is pinned to a fixed centre inside it.
        """
        bold = config.get("font_bold")
        lyric_h = (text_mod.line_height(config.get("font_size"), bold)
                   * geometry.max_lines())
        sub_h = text_mod.line_height(config.get("sub_font_size"), False)
        rows = 1 + len(self.sub_kinds)
        row_h = lyric_h + sub_h * len(self.sub_kinds) + LINE_GAP * (rows - 1)
        width = self._target_width()
        glassed = self._glassed()
        return {
            "lyric_h": lyric_h,
            "sub_h": sub_h,
            "row_h": row_h,
            "width": width,
            "text_w": width - 2 * SIDE_PAD,
            "window_h": geometry.window_height(row_h, glassed),
            "current_center": geometry.current_center(row_h, glassed),
        }

    def _resize_window(self):
        m = self._metrics()
        area, _ = self._work_area()
        x, bottom_y = geometry.window_origin(
            area, m["width"], m["window_h"], config.get("corner"),
            config.get("margin_right"), config.get("margin_top"))
        # `window_origin` answers in a bottom-left system because that is
        # what both platforms' placement maths was written in. Qt wants the
        # top edge, so it is flipped once, here.
        top_y = area[1] + area[3] - (bottom_y - area[1]) - m["window_h"]
        self.setGeometry(int(x), int(top_y), int(m["width"]),
                         int(m["window_h"]))
        self.pane.setGeometry(self.geometry())
        self._width = m["width"]
        self._sized = True
        return m

    # ------------------------------------------------------------- contents

    def set_track_lines(self, texts, subs=()):
        """Remember the whole song, so the window can be sized once.

        Sizing to whichever line happens to be on screen makes the overlay
        jump left and right on every line. One width for the song holds
        still and still fits the longest line.

        `subs` is every pronunciation and translation the song will show.
        They have to be in here: a translation is routinely longer than the
        line it translates, and a window cut to the lyrics alone leaves them
        nowhere to go.
        """
        texts = tuple(texts or ())
        subs = tuple(subs or ())
        if texts == self.track_texts and subs == self.track_subs:
            return
        # Between songs the lyrics are briefly empty. Collapsing to the
        # minimum width for that moment makes the overlay lurch across the
        # screen and back, so the last known width simply stays.
        if not texts:
            self.track_texts = texts
            self.track_subs = subs
            return
        self.track_texts = texts
        self.track_subs = subs
        self.track_extent = self._measure_track()
        self._relayout()

    def _measure_track(self):
        """Width of the widest thing the song will draw.

        Each group is measured at the size it is actually drawn in — the
        lyrics at the playing-line size, the sub-lines at theirs — because
        measuring a translation with the big font overstates it by half.
        """
        bold = config.get("font_bold")
        return max(
            text_mod.widest(self.track_texts, config.get("font_size"), bold),
            text_mod.widest(self.track_subs, config.get("sub_font_size")),
        )

    def set_sub_kinds(self, kinds):
        kinds = tuple(k for k in SUB_KINDS if k in kinds)
        if kinds != self.sub_kinds:
            self.sub_kinds = kinds
            self._relayout()

    def set_tempo(self, bpm):
        self.bpm = bpm

    def set_backdrop(self, dark_flags, album_url):
        """Adapt text colour per line to what is behind each one."""
        changed = dark_flags != self.dark_flags or album_url != self.album_url
        self.dark_flags = list(dark_flags)
        self.album_url = album_url
        if changed:
            self._relayout()

    def _kinds_for(self, slot):
        """Which sub-lines this row shows."""
        kinds = self.sub_kinds
        if config.get("romanize_current_only") and slot != SLOT_CURRENT:
            kinds = tuple(k for k in kinds if k != "rom")
        return kinds

    def _glassed(self):
        return bool(config.get("glass"))

    def _plated(self):
        """Whether a bright desktop turns this row's glass into a panel."""
        return self._glassed() and config.get("glass_on_light") != "glass"

    def _row_dark(self, slot):
        """Whether this row's text should be coloured for a dark ground.

        With a dark panel beneath it the answer is yes even on a white
        desktop: the panel is what the words sit on, not the desktop.
        Left as glass, the desktop is the ground and the words go dark.
        """
        dark = self.dark_flags[slot] if slot < len(self.dark_flags) else True
        return True if dark else self._plated()

    # --------------------------------------------------------------- render

    def show_rows(self, idx, rows):
        """`rows` is one dict per slot with 'lyric' and any sub-line keys.

        Deliberately not `render`: QWidget already has one, Qt calls it
        internally, and PySide dispatches those calls into a Python
        override. Shadowing it with a different signature turns any
        `widget.grab()` anywhere into a TypeError from inside Qt.
        """
        signature = (idx, tuple(tuple(sorted(row.items())) for row in rows))
        if signature == self.last_signature:
            return

        # Any small forward move scrolls; only seeks, track changes and
        # late-arriving translations redraw without animating. Snapping on a
        # skipped line is what makes playback look stuttery.
        stepped = (
            isinstance(idx, int)
            and isinstance(self.last_idx, int)
            and 0 < idx - self.last_idx <= MAX_SCROLL_STEP
        )
        self.last_idx = idx
        self.last_signature = signature
        self.rows = rows

        before = list(self.layout_pos)
        self._relayout()
        if stepped and config.get("animate"):
            self._start_scroll(before)
        else:
            self._offsets = [0.0] * SLOT_COUNT
            self._scroll_timer.stop()
        self.update()

    def _relayout(self):
        """Place every row from the height its own text actually needs.

        Giving each row the tallest row's height leaves a hole under short
        lines; measuring per row keeps the stack tight and lets one long
        line wrap without dragging the others with it.
        """
        m = self._metrics()
        # Height as well as width. Turning a translation on adds a line to
        # every row and so changes what the tallest row can be — the window
        # was only ever re-cut when the *width* moved, so the extra height
        # was laid out above a window that had not grown to hold it and the
        # top line was simply gone.
        if (not self._sized
                or abs(self.width() - m["width"]) > 1
                or abs(self.height() - m["window_h"]) > 1):
            m = self._resize_window()

        bold = config.get("font_bold")
        heights, boxes = [], []
        for i in range(SLOT_COUNT):
            row = self.rows[i] if i < len(self.rows) else {}
            cap = self._cap_for(row)
            sizes = []
            for key in ("lyric",) + self._kinds_for(i):
                content = row.get(key, "")
                size, is_main = self._size_for(key, row, i)
                _w, h = text_mod.measure(
                    content, size, bold and is_main, m["text_w"], cap)
                if not content or not content.strip():
                    h = text_mod.line_height(size, bold and is_main)
                sizes.append((key, size, is_main, h))
            total = sum(s[3] for s in sizes) + LINE_GAP * (len(sizes) - 1)
            heights.append(max(total, 1.0))
            boxes.append(sizes)

        self.layout_pos = geometry.stack(heights, m["row_h"], self._glassed())
        self.row_boxes = list(zip(heights, boxes))
        # Every cached outline was built against the numbers that just
        # changed, so none of them can be trusted any more.
        self._ink = None
        self.update()

    def _cap_for(self, row):
        if row.get("credit") or row.get("muted"):
            return CREDIT_MEASURE_CAP
        if self._extend_overflows():
            return CREDIT_MEASURE_CAP     # "more than one line", i.e. wrap
        return None

    def _size_for(self, key, row, slot):
        """The point size this line is set at, and whether it is a lyric.

        A sub-line never takes the bold weight, even when the lyrics do.
        Weight is the cheapest hierarchy there is and it survives any
        backdrop; matching the lyric's weight threw it away and left the
        pronunciation shouting as loudly as the words being sung.
        """
        main = key == "lyric"
        credit = bool(row.get("credit"))
        muted = bool(row.get("muted"))
        base = config.get("font_size") if main else config.get("sub_font_size")
        if credit or muted:
            base = config.get("sub_font_size")
        size = max(round(base * SLOT_SCALE[slot]), 8)
        return size, (main or muted) and not credit

    # ---------------------------------------------------------------- paint

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.setRenderHint(QPainter.TextAntialiasing, True)
        try:
            self._paint(painter)
        except Exception:
            # A frame that raises must cost one frame, not the app. The Mac
            # gets this from `safety.guard` around its timer callbacks; a Qt
            # paint event that raises leaves the widget half-drawn and, on
            # some styles, stops repainting altogether.
            safety.log("[오버레이 그리기] 예외")
        finally:
            painter.end()

    def _paint(self, painter):
        if not self.rows or not self.row_boxes:
            return
        glassed = self._glassed()
        pills = []

        for i in range(SLOT_COUNT):
            alpha = geometry.alpha(i, self._row_dark(i))
            if alpha <= 0.0 or i >= len(self.row_boxes):
                continue
            ink = self._ink_for(i)
            if ink is None:
                continue

            # Rows are laid out bottom-up like the Mac's and drawn top-down
            # like everything in Qt; the flip happens once, here. The scroll
            # offset rides on top of it, so an animating row is simply this
            # row drawn a little away from where it belongs.
            height = self.row_boxes[i][0]
            bottom = self.layout_pos[i] + self._offsets[i]
            top = self.height() - bottom - height

            painter.save()
            painter.translate(0.0, top)
            painter.setOpacity(alpha)

            if glassed and ink["pill"] is not None:
                pills.append((i, ink["pill"].translated(0.0, top)))
                self._draw_pane(painter, ink["pill"], i, alpha)

            if ink["halo"] is not None:
                painter.drawImage(ink["halo_at"], ink["halo"])
            self._fill_text(painter, ink, i, glassed)
            painter.restore()

        self._sync_pane(pills)

    def _ink_for(self, slot):
        """The outlines for one row, built once and kept until they change.

        Turning glyphs into a path is not cheap, and an animated gradient
        asks for the same row twenty-four times a second while nothing
        about its shape moves. So shape and colour are separated the way
        the Mac separates re-laying-out a row from repainting it: this is
        the layout half, invalidated only when the words, the font or the
        geometry actually change. The halo is cached with it for the same
        reason — it depends on the shape and not on the colour.
        """
        if self._ink is None:
            self._ink = [False] * SLOT_COUNT
        cached = self._ink[slot]
        if cached is not False:
            return cached
        built = self._build_ink(slot)
        self._ink[slot] = built
        return built

    def _build_ink(self, slot):
        """Lay one row's words out at a nominal top of zero.

        Nominal, because the row is then *drawn* wherever the stack and the
        scroll put it. Building at the final position instead would mean
        rebuilding every path on every frame of an animation, which is the
        one thing this cache exists to avoid.
        """
        if slot >= len(self.row_boxes):
            return None
        row = self.rows[slot] if slot < len(self.rows) else {}
        height, sizes = self.row_boxes[slot]
        bold = config.get("font_bold")
        text_w = self.width() - 2 * SIDE_PAD
        align_right = geometry.aligns_right()
        cap = self._cap_for(row)
        wrap = cap is not None or geometry.overflow_mode() == "wrap"
        lines = geometry.max_lines() if cap is None else cap

        main_path = QPainterPath()
        sub_path = QPainterPath()
        y = 0.0
        left = right = lowest = None

        for key, size, is_main, line_h in sizes:
            content = row.get(key, "")
            if content and content.strip():
                box = QRectF(SIDE_PAD + FIELD_INSET, y,
                             text_w - 2 * FIELD_INSET, line_h)
                target = main_path if key == "lyric" else sub_path
                mark = text_mod.add_to_path(
                    target, content, text_mod.font(size, bold and is_main),
                    box, align_right, lines if key == "lyric" else 1,
                    wrap if key == "lyric" else False)
                if mark is not None:
                    left = (mark.left() if left is None
                            else min(left, mark.left()))
                    right = (mark.right() if right is None
                             else max(right, mark.right()))
                    lowest = (mark.bottom() if lowest is None
                              else max(lowest, mark.bottom()))
            y += line_h + LINE_GAP

        if left is None:
            return None

        box = QRectF(left, 0.0, right - left, (lowest or 0.0))
        halo, halo_at = (None, None)
        if not self._glassed():
            halo, halo_at = _halo_image(main_path, sub_path,
                                        self._row_dark(slot))
        return {
            "box": box,
            "main": main_path,
            "sub": sub_path,
            "pill": self._pill_for(box, height, 0.0),
            "halo": halo,
            "halo_at": halo_at,
        }

    def _pill_for(self, box, height, top):
        """Size one line's pane to the words it sits behind.

        Each line carries its own pane so it hugs that line and travels with
        it. One shared panel had to span the longest line and resized on
        every change, which drew the eye more than the words.
        """
        if box.width() <= 0:
            return None
        width = box.width() + 2 * GLASS_PAD_X
        pill_h = height + 2 * GLASS_PAD_Y
        x = box.left() - GLASS_PAD_X
        # The lift centres the pane on the ink rather than on the font's
        # line box, which reserves room under the baseline that Hangul has
        # no use for. See GLASS_OPTICAL_LIFT.
        y = top - GLASS_PAD_Y + GLASS_OPTICAL_LIFT
        return QRectF(x, y, width, pill_h)

    def _draw_pane(self, painter, pill, slot, alpha):
        """The plate, when the pane is not real acrylic.

        Two cases land here. On a bright desktop with the default setting
        the pane is *meant* to be a flat dark plate — that is the whole
        `glass_on_light` argument, and it is the same on both systems. And
        on a machine with no acrylic to be had, the plate stands in for it
        everywhere. The blurred pane, where there is one, is drawn by the
        compositor on the window underneath and needs nothing here.
        """
        over_light = not (self.dark_flags[slot]
                          if slot < len(self.dark_flags) else True)
        wants_plate = (over_light and self._plated()) or not glass.available()
        if not wants_plate:
            return
        radius = geometry.corner_radius(pill.height())
        colour = QColor.fromRgbF(
            PLATE_WHITE, PLATE_WHITE, PLATE_WHITE,
            max(PLATE_ALPHA, float(config.get("glass_tint_alpha"))) * alpha)
        painter.setPen(Qt.NoPen)
        painter.setBrush(colour)
        painter.drawRoundedRect(pill, radius, radius)

    def _fill_text(self, painter, ink, slot, glassed):
        row = self.rows[slot] if slot < len(self.rows) else {}
        dark = self._row_dark(slot)
        credit = bool(row.get("credit"))

        stops = painting.gradient_stops(
            dark, config.get("gradient_source"), config.get("custom_color"),
            self.album_url, glass=glassed)

        if config.get("text_gradient") and not credit:
            shape = geometry.gradient_shape(self.album_url)
            brush = painting.gradient_brush(
                ink["main"].boundingRect(), painting.arrange(stops, shape),
                angle=shape["angle"], style=shape["style"],
                phase=self.flow_phase)
        else:
            brush = painting.solid_color(stops[0])
        painter.fillPath(ink["main"], brush)

        if not ink["sub"].isEmpty():
            # Pronunciations and translations come off the song's palette so
            # they still belong to the track, but flat and desaturated so the
            # eye reaches the sung line first. It buys the frame rate back
            # too: these were the extra gradient fills done every tick.
            painter.fillPath(
                ink["sub"], painting.sub_color(stops, dark, glass=glassed))

    def _sync_pane(self, pills):
        """Hand the pill shapes to the blurred window underneath."""
        if not self._glassed() or not glass.available():
            self.pane.hide_pane()
            return
        shapes = []
        for slot, pill in pills:
            over_light = not (self.dark_flags[slot]
                              if slot < len(self.dark_flags) else True)
            if over_light and self._plated():
                continue          # this row is a painted plate, not a pane
            shapes.append((pill.x(), pill.y(), pill.width(), pill.height(),
                           geometry.corner_radius(pill.height())))
        self.pane.show_pane(self.geometry(), shapes,
                            self.devicePixelRatioF())

    # ------------------------------------------------------------ animation

    def _start_scroll(self, before):
        """Each row starts where the row below it sat, and settles into place.

        The stack cannot slide as one piece because the rows are not the
        same height — a wrapped line is twice a plain one. Every row gets
        its own travel, and they are all driven off one timer.
        """
        if not before or len(before) < SLOT_COUNT:
            return
        self._paths = []
        for i in range(SLOT_COUNT):
            travel = (before[i + 1] - self.layout_pos[i]
                      if i + 1 < len(before) else 0.0)
            if abs(travel) <= 0.5:
                self._paths.append(None)
                continue
            self._paths.append(motion_mod.path(travel, fps=SCROLL_FPS))
        self._scroll_started = time.monotonic()
        self._offsets = [
            (p[0] if p else 0.0) for p in self._paths
        ]
        if not self._scroll_timer.isActive():
            self._scroll_timer.start(int(1000 / SCROLL_FPS))

    def _scroll_tick(self):
        if not self._paths:
            self._scroll_timer.stop()
            return
        elapsed = time.monotonic() - self._scroll_started
        frame = int(elapsed * SCROLL_FPS)
        done = True
        for i, curve in enumerate(self._paths):
            if not curve:
                self._offsets[i] = 0.0
                continue
            if frame >= len(curve) - 1:
                self._offsets[i] = 0.0
            else:
                self._offsets[i] = curve[frame]
                done = False
        self.update()
        if done:
            self._paths = None
            self._scroll_timer.stop()

    def _flow_tick(self):
        now = time.monotonic()
        last = self._flow_last
        self._flow_last = now
        if last is None or not self.isVisible():
            return
        # Painting a colour nobody can see is the easiest work to skip.
        if self.isMinimized() or not self._on_screen():
            return
        if _low_power():
            # Somebody watching their battery has said what they want. A
            # drifting gradient is the first thing that should go.
            return
        self.advance_flow(now - last)

    def _on_screen(self):
        screen = self._screen()
        return screen is not None

    def advance_flow(self, elapsed):
        """Slide the flowing gradient along. No-op for the static styles."""
        if not config.get("text_gradient"):
            return
        style = geometry.gradient_shape(self.album_url)["style"]
        if style not in painting.ANIMATED_STYLES:
            return
        # Each style reads the clock at its own pace — a rotation that
        # matches the flow's cycle speed whips around mechanically.
        speed = (geometry.flow_speed(self.bpm)
                 * painting.STYLE_CLOCK.get(style, 1.0))
        # The exact phase is kept apart from the rounded one. Adding onto
        # the rounded value throws away any step smaller than half a notch,
        # which left every slow speed sitting perfectly still.
        self.flow_exact += elapsed * speed
        stepped = round(self.flow_exact % 1.0, FLOW_ROUND)
        if stepped == self.flow_phase:
            return
        self.flow_phase = stepped
        painting.drop_gradient_cache()
        self._frame_no += 1
        # Only the line being sung is repainted every frame; the quiet rows
        # drift slowly enough that a third of the rate is invisible on them
        # and is most of the saving.
        self.update()

    # ------------------------------------------------------------ lifecycle

    def show_overlay(self):
        # Re-ordering an already-visible window every frame makes the
        # compositor restart its work and visibly hitches the scroll.
        if not self.isVisible():
            self.pane.follow(self)
            self.show()
            self._register()
            self._last_assert = time.monotonic()
            return
        now = time.monotonic()
        if now - self._last_assert >= REASSERT_INTERVAL:
            self._last_assert = now
            self._reassert()

    def _reassert(self):
        """Claim the front again, and come across if the desktop changed.

        `isVisible` is the window's own opinion. A topmost window can lose
        its place — another topmost window, a display waking, a full-screen
        app taking over — and still answer yes, and then nothing ever brings
        it back. Claiming the front now and then costs nothing at this rate
        and heals that on its own.

        Windows also has virtual desktops, and a window belongs to the one
        it was created on. The Mac equivalent is a collection behaviour that
        says "join all Spaces"; Windows has no public way to say that, so
        this notices it has been left behind and comes across instead.
        """
        self.raise_()
        self.pane.follow(self)
        try:
            if not _on_current_desktop(int(self.winId())):
                self.hide()
                self.show()
                self.raise_()
        except Exception:
            pass

    def _register(self):
        """Keep our own windows out of the picture we sample.

        Done on show rather than in the constructor: a window has no native
        handle until it is realised, and calling this before then silently
        does nothing — which shows up much later as the overlay reading its
        own brightness and flickering between light and dark.
        """
        try:
            backdrop_impl.exclude_from_capture(int(self.winId()))
            self.pane.register()
        except Exception:
            pass

    def hide_overlay(self):
        self.pane.hide_pane()
        self.hide()

    def text_rects(self):
        """Where each slot's text actually sits, in window coordinates.

        Bottom-left origin, matching what the Mac backend hands its
        sampler, because `core` treats this as one interface. The labels
        span the full width but the text is aligned to one side, so
        sampling the whole row would average in whatever is behind the
        empty half and pick the wrong scheme.
        """
        rects = []
        bold = config.get("font_bold")
        text_w = self.width() - 2 * SIDE_PAD
        for i in range(SLOT_COUNT):
            if i >= len(self.row_boxes) or i >= len(self.layout_pos):
                rects.append(None)
                continue
            row = self.rows[i] if i < len(self.rows) else {}
            content = row.get("lyric", "")
            if not content or not content.strip():
                rects.append(None)
                continue
            height, sizes = self.row_boxes[i]
            size, is_main = self._size_for("lyric", row, i)
            width, line_h = text_mod.measure(
                content, size, bold and is_main, text_w, self._cap_for(row))
            width = min(width, text_w)
            if width < 1:
                rects.append(None)
                continue
            top_of_row = self.layout_pos[i] + height
            y = top_of_row - line_h
            x = (SIDE_PAD + text_w - width if geometry.aligns_right()
                 else SIDE_PAD)
            rects.append((x, y, width, line_h))
        return rects

    def _on_config_change(self, key):
        # `None` means everything changed at once — a reset — so nothing is
        # safe to assume still holds.
        if key in ("enabled",):
            return
        if key is None or key in ("font_size", "sub_font_size", "font_family",
                                  "font_bold", "lyric_overflow"):
            self.track_extent = self._measure_track()
        if key is None or key == "glass_tint_alpha":
            glass.refresh_availability()
        self._resize_window()
        self._relayout()


# How far outside the glyphs the halo reaches, and how coarse the blur is
# allowed to be. Downsampling by this much and smoothly scaling back is a
# box blur in two calls — visually indistinguishable from a Gaussian at
# this radius, and roughly two orders of magnitude cheaper than blurring
# the pixels ourselves in Python.
HALO_PAD = int(TEXT_SHADOW_BLUR * 2)
HALO_DOWNSCALE = 4


def _halo_image(main_path, sub_path, dark):
    """A soft glow in the opposite tone, sized to the words it sits behind.

    The Mac hands an `NSShadow` to the text system and lets AppKit blur it.
    Qt fills paths and has nothing equivalent, so the halo is rendered
    here: the glyph outlines go into a small image, that image is scaled
    down and smoothly back up — which *is* a blur — and the result is drawn
    under the words.

    Not a stroke. A stroke was tried on the Mac and rejected in as many
    words: it reads as a hard edge around every letter and cheapens the
    text. This keeps the soft falloff a shadow has.

    Light desktops are usually the busy ones, so they get a firmer halo,
    which is the same asymmetry the Mac uses and the same two numbers.
    """
    combined = QPainterPath(main_path)
    if not sub_path.isEmpty():
        combined.addPath(sub_path)
    bounds = combined.boundingRect()
    if bounds.isEmpty():
        return None, None

    box = bounds.adjusted(-HALO_PAD, -HALO_PAD, HALO_PAD, HALO_PAD)
    width = max(int(box.width()), 1)
    height = max(int(box.height()), 1)
    if width * height > 4000000:
        # A pathological line; the halo is a nicety and not worth the memory.
        return None, None

    tone = 0.0 if dark else 1.0
    strength = 0.45 if dark else 0.85

    stamp = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    stamp.fill(Qt.transparent)
    painter = QPainter(stamp)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.translate(-box.left(), -box.top())
    painter.fillPath(combined, QColor.fromRgbF(tone, tone, tone, strength))
    painter.end()

    small = stamp.scaled(
        max(width // HALO_DOWNSCALE, 1), max(height // HALO_DOWNSCALE, 1),
        Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
    blurred = small.scaled(width, height, Qt.IgnoreAspectRatio,
                           Qt.SmoothTransformation)
    return blurred, QPointF(box.left(), box.top())


class _GlassPane(QWidget):
    """The blurred window the pills are cut out of.

    It never draws anything itself — its whole job is to be a window that
    the compositor blurs, shaped to the pills. Everything visible on it is
    what is behind it, which is the point.
    """

    def __init__(self):
        super().__init__(None)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._applied = False
        self._shape = None

    def register(self):
        try:
            backdrop_impl.exclude_from_capture(int(self.winId()))
        except Exception:
            pass

    def follow(self, owner):
        """Sit directly under the words and stay there."""
        self.setGeometry(owner.geometry())
        if not self.isVisible():
            self.show()
        self.raise_()
        owner.raise_()

    def show_pane(self, rect, pills, scale):
        if not pills:
            self.hide_pane()
            return
        self.setGeometry(rect)
        if not self._applied:
            self.show()
            tint = glass.pack_tint(
                PLATE_WHITE,
                max(float(config.get("glass_tint_alpha")), 0.10)
                if config.get("glass_clear") else
                max(float(config.get("glass_tint_alpha")), 0.28))
            self._applied = glass.apply_acrylic(int(self.winId()), tint)
            self.register()
        shape = tuple((round(p[0], 1), round(p[1], 1), round(p[2], 1),
                       round(p[3], 1)) for p in pills)
        if shape != self._shape:
            self._shape = shape
            glass.set_pill_region(int(self.winId()), pills, scale)
        if not self.isVisible():
            self.show()

    def hide_pane(self):
        self._shape = None
        if self.isVisible():
            self.hide()


def _low_power():
    """Whether Windows is in a battery-saving mode.

    The counterpart of `NSProcessInfo.isLowPowerModeEnabled`. Reported
    through the same system power status the battery flyout reads, so a
    laptop on Battery Saver stops repainting a drifting gradient twenty-four
    times a second without anybody having to ask it to.
    """
    import ctypes
    from ctypes import wintypes

    class SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [("ACLineStatus", wintypes.BYTE),
                    ("BatteryFlag", wintypes.BYTE),
                    ("BatteryLifePercent", wintypes.BYTE),
                    ("SystemStatusFlag", wintypes.BYTE),
                    ("BatteryLifeTime", wintypes.DWORD),
                    ("BatteryFullLifeTime", wintypes.DWORD)]

    try:
        status = SYSTEM_POWER_STATUS()
        if not ctypes.WinDLL("kernel32").GetSystemPowerStatus(
                ctypes.byref(status)):
            return False
        # SystemStatusFlag is 1 while Battery Saver is on. It only exists
        # from Windows 10 onward; older builds report 0 and simply never
        # take this branch, which is the same as not having the feature.
        return bool(status.SystemStatusFlag)
    except Exception:
        return False


_desktop_manager = None
_desktop_probed = False


def _virtual_desktop_manager():
    """The shell's virtual-desktop manager, created once, or None.

    Raw COM through ctypes rather than a binding package: this is three
    calls and one vtable slot, and it is not worth a dependency. The
    interface is the one publicly documented piece of the virtual-desktop
    API — everything people use to *pin* a window to every desktop is
    undocumented and version-specific, which is why this app notices and
    follows instead of pinning.
    """
    global _desktop_manager, _desktop_probed
    if _desktop_probed:
        return _desktop_manager
    _desktop_probed = True
    try:
        import ctypes
        from ctypes import wintypes

        ole32 = ctypes.WinDLL("ole32")
        # Apartment-threaded, and a second call on an already-initialised
        # thread returns S_FALSE rather than failing — which is why the
        # result is not checked. Qt has already initialised COM on the GUI
        # thread; this only matters when it has not.
        ole32.CoInitializeEx(None, 0x2)

        clsid = _guid("{AA509086-5CA9-4C25-8F95-589D3C07B48A}")
        iid = _guid("{A5CD92FF-29BE-454C-8D04-D82879FB3F1B}")
        pointer = ctypes.c_void_p()
        CLSCTX_ALL = 0x17
        if ole32.CoCreateInstance(ctypes.byref(clsid), None, CLSCTX_ALL,
                                  ctypes.byref(iid),
                                  ctypes.byref(pointer)) != 0:
            return None
        _desktop_manager = pointer
    except Exception:
        _desktop_manager = None
    return _desktop_manager


def _guid(text):
    import ctypes
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD),
                    ("Data3", wintypes.WORD), ("Data4", ctypes.c_byte * 8)]

    value = GUID()
    if ctypes.WinDLL("ole32").CLSIDFromString(text, ctypes.byref(value)) != 0:
        raise OSError(f"bad GUID {text}")
    return value


def _on_current_desktop(hwnd):
    """Whether this window is on the virtual desktop being looked at.

    True when the answer cannot be had, which is the safe reading: the
    caller responds to False by hiding and re-showing the window, and doing
    that on a machine where the question is meaningless would flicker the
    overlay every couple of seconds for no reason.
    """
    manager = _virtual_desktop_manager()
    if manager is None or not hwnd:
        return True
    try:
        import ctypes
        from ctypes import wintypes

        # Slot 3: the three IUnknown methods come first, then
        # IsWindowOnCurrentVirtualDesktop.
        vtable = ctypes.cast(
            manager, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        prototype = ctypes.WINFUNCTYPE(
            ctypes.HRESULT, ctypes.c_void_p, wintypes.HWND,
            ctypes.POINTER(wintypes.BOOL))
        method = prototype(vtable[3])
        answer = wintypes.BOOL()
        if method(manager, wintypes.HWND(hwnd), ctypes.byref(answer)) != 0:
            return True
        return bool(answer.value)
    except Exception:
        return True
