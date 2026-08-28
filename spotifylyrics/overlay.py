"""The floating, click-through lyrics HUD."""

import math
import time

import objc
from AppKit import (
    NSColor,
    NSFont,
    NSFontAttributeName,
    NSFontWeightMedium,
    NSFontWeightRegular,
    NSForegroundColorAttributeName,
    NSGraphicsContext,
    NSMutableParagraphStyle,
    NSPanel,
    NSParagraphStyleAttributeName,
    NSScreen,
    NSShadow,
    NSShadowAttributeName,
    NSStringDrawingUsesLineFragmentOrigin,
    NSTextAlignmentLeft,
    NSTextAlignmentRight,
    NSTextField,
    NSView,
    NSWindow,
    NSWindowCollectionBehaviorCanJoinAllSpaces,
    NSWindowCollectionBehaviorFullScreenAuxiliary,
    NSWindowCollectionBehaviorIgnoresCycle,
    NSWindowCollectionBehaviorStationary,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskNonactivatingPanel,
    NSWindowOcclusionStateVisible,
    NSBackingStoreBuffered,
)
from Foundation import (
    NSProcessInfo,
    NSAttributedString,
    NSMakePoint,
    NSMakeRect,
    NSMakeSize,
    NSObject,
    NSTimer,
    NSValue,
)
from Quartz import (
    CABasicAnimation,
    CAKeyframeAnimation,
    CAMediaTimingFunction,
    CASpringAnimation,
    CATransform3DConcat,
    CATransform3DIdentity,
    CATransform3DMakeScale,
    CATransform3DMakeTranslation,
)

from .config import config
from . import safety
from . import palette

# Liquid Glass is macOS 26 and up. Importing it unguarded would stop the app
# from starting at all on anything older, so the feature simply goes missing.
try:
    from AppKit import (
        NSGlassEffectView,
        NSGlassEffectViewStyleClear,
        NSGlassEffectViewStyleRegular,
    )
    GLASS_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on the host OS
    NSGlassEffectView = None
    NSGlassEffectViewStyleClear = NSGlassEffectViewStyleRegular = 0
    GLASS_AVAILABLE = False

# NSStatusWindowLevel (25) is the usual home for something that rides over
# full-screen apps, and it is enough for nearly everything. Some browsers
# are not nearly everything: Dia keeps its full-screen chrome at 26, which
# put the lyrics behind it — visible everywhere else, gone in that one app.
#
# Two above the status bar clears that and stays far below the levels that
# matter: pop-up menus sit at 101 and the screen saver at 1000, so system
# UI and alerts still come out on top of us, which is as it should be.
OVERLAY_LEVEL = 27
SPRING_MASS = 1.0
MAX_SCROLL_STEP = 3
_duration_cache = {}

# How the two apps we are matching move their lyrics. Apple Music rides a
# SwiftUI spring; YouTube Music uses Material's "emphasized" curve, which
# never overshoots but coasts to a long stop.
SAVED_PREFIX = "saved:"
MOTION_PRESETS = {
    # Pulled further apart than the stock values: at 0.86 damping and a
    # 0.45s ease the two were near-indistinguishable side by side.
    "apple": {"kind": "spring", "response": 0.42, "damping": 0.72},
    "youtube": {"kind": "ease", "duration": 0.68, "control": (0.05, 0.7, 0.1, 1.0)},
    # Sails past the mark and drops back onto it — a loose spring, so the
    # overshoot lands above the target rather than dipping below first.
    "overshoot": {"kind": "spring", "response": 0.45, "damping": 0.55},
    # Winds back before it rises — no shipping app does this, but it reads
    # as deliberate anticipation rather than a plain slide.
    "dip": {
        "kind": "dip", "response": 0.50, "damping": 0.97,
        "dip": 4.0, "wind": 0.13,
    },
    # The four above vary mostly in how much they overshoot. These vary in
    # the other directions — how fast, and whether a spring is involved at
    # all — so the list reads as a set of choices instead of one idea at
    # four settings.
    #
    # Quick and done. Nothing to watch; the line is simply there.
    "snap": {"kind": "spring", "response": 0.20, "damping": 1.0},
    # Slow and heavy, arriving rather than moving. For a quiet desk.
    "drift": {"kind": "spring", "response": 0.95, "damping": 1.0},
    # Several visible swings before it settles. Loose on purpose.
    "bounce": {"kind": "spring", "response": 0.55, "damping": 0.30},
    # No spring anywhere: one even curve in, one out. Mechanical, calm,
    # and the only one here that never passes its mark.
    "glide": {"kind": "ease", "duration": 0.52, "control": (0.4, 0.0, 0.2, 1.0)},
    # Holds still a beat, then goes — the pause is the whole effect.
    "hold": {"kind": "ease", "duration": 0.62, "control": (0.9, 0.0, 0.15, 1.0)},
}
DIP_FRAMES = 10
# Phase steps for the flowing gradient — quantised to keep images cached.
# No quantising. It was there to keep the pattern-image cache warm, but a
# fixed notch count cannot suit eight styles at once: a slow rotation moved
# less than one notch per frame and so advanced in visible jerks. Drawing a
# fresh image every frame costs 0.4ms — cheaper than the stutter.
FLOW_ROUND = 5   # decimals, only so the cache key stays finite
# The colour gets its own clock. The app's main tick is 10Hz — plenty for
# advancing lyrics, but a colour that jumps ten times a second reads as a
# stutter, not a flow.
#
# 24 rather than 30. Measured over twelve seconds, one animated style cost
# 20% of a core against 4% for a still one — five times, paid continuously
# by a menu-bar app somebody leaves open all day. 24 is film's own rate and
# the drop is not visible on a slow colour drift; the rest of the saving
# comes from sub-lines no longer being painted with a gradient at all.
FLOW_FPS = 24.0
# Stand-in tempo for songs with no BPM, so the colour keeps roughly the
# pace it would have had if we had found one.
ASSUMED_BPM = 110.0
# How often the overlay insists on its place in the window list again.
REASSERT_INTERVAL = 2.0
# The line being sung is the one the eye is on; the rows above and below are
# dimmer and smaller, and their colour drifts slowly. Repainting them on
# every frame cost as much as the line that matters and showed nothing.
QUIET_ROW_EVERY = 3

# The window sizes itself to the song; these bound how far it may go.
MIN_WIDTH = 320
WIDTH_SHARE = 0.46

SIDE_PAD = 20
ROW_GAP = 6
# Space between a lyric and its pronunciation/translation lines.
LINE_GAP = 2
BOTTOM_PAD = 10
TOP_PAD = 10

TEXT_SHADOW_BLUR = 6.0

# On a white desktop a clear pane is barely a pane, and the words are then
# asked to go dark to survive the brightness behind them — which is where
# the album's colours die. A peach-and-lavender palette held under a 0.30
# luminance ceiling is two muddy greys.
#
# Tinting the glass does not rescue it. Liquid Glass treats a tint as a
# hue, not as an opacity, and a black tint at full strength over white
# still comes back light. So on a light desktop the row stops being glass
# and becomes a plate: one flat dark rounded rectangle, drawn by us, at a
# darkness we choose. The words then have a night of their own to sit on
# and can keep the full brightness and saturation they have on a dark
# desktop. It reads as a deliberate second material rather than as glass
# that has failed.
PLATE_ALPHA = 0.80
PLATE_WHITE = 0.05

# Padding between the text and the edge of the glass panel.
GLASS_PAD_X = 14
GLASS_PAD_Y = 5
# One corner radius, held constant no matter what the pill does.
#
# The radius used to be derived from the pill's own height, which meant the
# shape changed identity as the text changed: half the height makes a
# stadium, and a stadium's corner is a plain semicircle — Apple's curve is
# only visible while the radius stays under half the height. Rows then
# disagreed with each other, a one-line row reading as a capsule beside a
# wrapped row that read as a rounded box. A fixed radius is what the system's
# own glass does: the curve belongs to the material, not to the box.
#
# 16 is not a taste call: it is what this machine's own windows use.
# `NSWindow._cornerRadius` reports 16.0, and a screen capture of a real
# window corner, fitted, agrees.
GLASS_CORNER = 16.0
# Apple's corners are not arcs. Measured off a window corner on this screen,
# a circle is the wrong shape by six times the residual of a superellipse —
# the curve leaves the straight edge earlier and flattens through the
# diagonal. Rather than approximate that with numbers of our own, the shape
# is asked of the system.
#
# The glass needs nothing for this: `setCornerRadius_` already draws a smooth
# corner (measured on screen at n=2.60 against a circle's 2.00). Only the
# previews, which have no glass to hand and would otherwise round with a
# bezier arc, have to ask for the curve by name.
GLASS_CORNER_CURVE = "continuous"     # kCACornerCurveContinuous
# How much of a pill's height the corner may claim. At exactly half, any
# curve whatsoever is a semicircle and the shape is a capsule — the smooth
# corner has nowhere to happen. Backing off leaves a little straight edge
# through the middle of the corner, which is the whole thing you are looking
# at. Only short rows ever hit this; taller pills get the full 16.
GLASS_CORNER_MAX_SHARE = 0.40
# The pill is built from the font's line box, which reserves room under the
# baseline for descenders. Hangul has none, so its ink sits high in that box
# and the words read as lifted inside their own glass. Measured at 29pt:
# 9.50pt of air above the ink against 10.50pt below. Half of that difference,
# applied to the pill, centres it on the ink.
#
# It is a nudge, not a rule — Latin with real descenders (g, y) already
# hangs low in the box and this pushes it 0.5pt lower still. That is the
# trade, and it is set here rather than buried so it can be argued with.
GLASS_OPTICAL_LIFT = 0.5
# What an NSTextFieldCell keeps for itself at each end of the line.
#
# `attr.size().width` is the typographic advance, and the window was sized
# from it directly — but the cell will not draw the string in that width. It
# reserves this much on the left and on the right, so a field cut to the
# advance truncates the last glyph and the longest line in the song loses its
# final character. Measured as exactly 2.0 at every size, weight and script
# tried (`cell.cellSize().width - attr.size().width` is a flat 4.0).
#
# It also moves the words: right-aligned text ends this far inside the
# field's right edge, so a pill placed against that edge sits off the text.
FIELD_INSET = 2.0

# Five stacked slots, top to bottom: one off-screen above, prev, current,
# next, one off-screen below. Lines scroll up through them by one step.
SLOT_COUNT = 5
# Fading toward white loses contrast far faster than fading toward black, so
# the quiet rows have to be held much closer to full strength on light desktops.
#
# Raised from 0.42/0.55. Transparency makes a hierarchy against a flat
# desktop and simply dissolves against a photograph — over album art or a
# video the neighbouring lines were not quiet, they were illegible. The
# hierarchy is carried by SLOT_SCALE, which a busy backdrop cannot erase;
# these only need to say "not this one".
SLOT_ALPHA = [0.0, 0.58, 1.0, 0.70, 0.0]
SLOT_ALPHA_LIGHT = [0.0, 0.72, 1.0, 0.82, 0.0]
# The playing line is the big one. This is a real font size per row rather
# than a layer transform — AppKit owns the layers of its views and resets
# any transform we set on the next layout pass.
SLOT_SCALE = [0.72, 0.72, 1.0, 0.72, 0.72]
# Credits are a roll of names, not something anyone sings along to. They get
# the small size and a flat colour, and they may wrap as deep as this — at
# that size three wrapped lines cost about what one lyric line does.
# Credits are set small and in one flat colour, so they can take as many
# lines as they need — a name cut off at "Ludwig Görans…" is worth nothing.
CREDIT_MAX_LINES = 0       # NSTextField reads 0 as "no limit"
CREDIT_MEASURE_CAP = 99    # _measure only needs "more than one" to wrap
SLOT_CURRENT = 2
VISIBLE_ROWS = 3

# Sub-line kinds stacked under each lyric, in display order.
SUB_KINDS = ("rom", "trans")


class Overlay(NSObject):
    def init(self):
        self = objc.super(Overlay, self).init()
        if self is None:
            return None
        self.last_idx = "__unset__"
        self.last_signature = None
        self.sub_kinds = ()
        self.rows = []
        self.dark_flags = [True] * 5
        self.album_url = None
        self.flow_phase = 0.0
        self.flow_exact = 0.0
        self.bpm = None
        self.layout_pos = []
        self.layout_box = []
        self.track_texts = ()
        self.track_subs = ()
        self.track_extent = 0.0
        self._flow_last = None
        self._frame_no = 0
        self._build()
        config.subscribe(self._on_config_change)
        # Colour animation runs on its own clock; the main tick only moves
        # lyrics. advance_flow() bails out cheaply when nothing is animated.
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1.0 / FLOW_FPS, self, "flowTick:", None, True
        )
        return self

    @safety.guard("색 애니메이션")
    def flowTick_(self, timer):
        now = time.monotonic()
        last = self._flow_last
        self._flow_last = now
        if last is None or not self.window.isVisible():
            return
        # Painting a colour nobody can see is the easiest work to skip.
        # A full-screen app or another Space hides the overlay while the
        # window still answers `isVisible`, and this is what notices.
        if not (self.window.occlusionState() & NSWindowOcclusionStateVisible):
            return
        # Somebody watching their battery has said what they want. A drifting
        # gradient is the first thing that should go.
        if NSProcessInfo.processInfo().isLowPowerModeEnabled():
            return
        self.advance_flow(now - last)

    # ---------------------------------------------------------------- build

    @objc.python_method
    def _build(self):
        rect = self._window_rect(self._metrics()["window_h"])
        # A non-activating panel is what actually follows the user across
        # Spaces and sits over full-screen apps; a plain window stays put on
        # the desktop it was created on.
        window = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
            NSBackingStoreBuffered,
            False,
        )
        window.setOpaque_(False)
        window.setBackgroundColor_(NSColor.clearColor())
        window.setHasShadow_(False)
        window.setIgnoresMouseEvents_(True)
        window.setFloatingPanel_(True)
        window.setHidesOnDeactivate_(False)
        # setFloatingPanel_ resets the level, so claim ours after it.
        window.setLevel_(OVERLAY_LEVEL)
        window.setCollectionBehavior_(
            NSWindowCollectionBehaviorCanJoinAllSpaces
            | NSWindowCollectionBehaviorFullScreenAuxiliary
            | NSWindowCollectionBehaviorStationary
            | NSWindowCollectionBehaviorIgnoresCycle
        )

        content = NSView.alloc().initWithFrame_(
            NSMakeRect(0, 0, rect.size.width, rect.size.height)
        )
        window.setContentView_(content)
        self.window = window
        self.content = content
        self.container = None
        self.slots = []

        self._rebuild_views()

    @objc.python_method
    def _rebuild_views(self):
        """Recreate the slot stack — called on any layout-affecting change."""
        for view in list(self.content.subviews()):
            view.removeFromSuperview()

        m = self._metrics()
        frame = NSMakeRect(0, 0, m["width"], m["window_h"])

        container = NSView.alloc().initWithFrame_(frame)
        container.setWantsLayer_(True)

        self.content.addSubview_(container)

        slots = []
        for i in range(SLOT_COUNT):
            slot = NSView.alloc().initWithFrame_(
                NSMakeRect(0, 0, m["width"], m["row_h"])
            )
            slot.setWantsLayer_(True)
            slot.setAlphaValue_(SLOT_ALPHA[i])

            entry = {"view": slot}

            # Each line carries its own pill so it hugs that line and travels
            # with it. One shared panel had to span the longest line and
            # resized on every change, which drew the eye more than the words.
            if config.get("glass") and GLASS_AVAILABLE:
                # The plate goes in first so the glass sits over it; only
                # ever one of the two is visible at a time.
                plate = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 10, 10))
                plate.setWantsLayer_(True)
                plate.layer().setCornerCurve_(GLASS_CORNER_CURVE)
                plate.setHidden_(True)
                slot.addSubview_(plate)
                entry["plate"] = plate

                pill = NSGlassEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, 10, 10))
                pill.setStyle_(
                    NSGlassEffectViewStyleClear
                    if config.get("glass_clear")
                    else NSGlassEffectViewStyleRegular
                )
                tint_alpha = config.get("glass_tint_alpha")
                pill.setTintColor_(
                    NSColor.colorWithCalibratedWhite_alpha_(0.0, tint_alpha)
                    if tint_alpha > 0.001
                    else None
                )
                slot.addSubview_(pill)
                entry["glass"] = pill

            for kind in ("lyric",) + self._kinds_for(i):
                label = _make_label(NSMakeRect(0, 0, m["text_w"], 10))
                label.setFrame_(NSMakeRect(SIDE_PAD, 0, m["text_w"], 10))
                slot.addSubview_(label)
                entry[kind] = label

            container.addSubview_(slot)
            slots.append(entry)

        self.container = container
        self.slots = slots
        self.last_idx = "__unset__"
        self.last_signature = None
        self._resize_window(m)
        # Paint straight away; otherwise the rows sit blank until the next tick.
        self._refresh_text()

    @objc.python_method
    def _resize_window(self, m):
        # Set outright rather than through the animator: everything that
        # positions text and pills reads this frame back immediately, and an
        # animated frame still holds the old value while it plays.
        self.window.setFrame_display_(
            self._window_rect(m["window_h"], m["width"]), True
        )
        frame = NSMakeRect(0, 0, m["width"], m["window_h"])
        self.content.setFrame_(frame)
        self.container.setFrame_(frame)

    @objc.python_method
    def _home_screen(self):
        """Which display the overlay belongs on, held still.

        `NSScreen.mainScreen()` is the screen holding the key window, not
        the main display — so on a second monitor the answer changed with
        whatever the listener happened to be typing in, and the lyrics moved
        across to meet it. The default is the screen that owns the menu bar,
        which is the one most people mean by "the main one"; a name in the
        settings pins it to that display instead.
        """
        screens = NSScreen.screens()
        if not screens:
            return self.window.screen() if getattr(self, "window", None) else None
        wanted = config.get("screen")
        if wanted:
            for screen in screens:
                if str(screen.localizedName()) == wanted:
                    return screen
            # Unplugged since it was chosen. The menu bar's screen is
            # always there.
        return screens[0]

    @objc.python_method
    def _window_rect(self, window_h, width=None):
        home = self._home_screen()
        screen = (home or NSScreen.mainScreen()).visibleFrame()
        width = float(width if width is not None else self._target_width())
        side_gap = config.get("margin_right")
        edge_gap = config.get("margin_top")
        corner = config.get("corner")

        if corner.endswith("left"):
            x = screen.origin.x + side_gap
        else:
            x = screen.origin.x + screen.size.width - width - side_gap

        if corner.startswith("bottom"):
            y = screen.origin.y + edge_gap
        else:
            y = screen.origin.y + screen.size.height - window_h - edge_gap
        return NSMakeRect(x, y, width, window_h)

    @objc.python_method
    def _glassed(self):
        return bool(config.get("glass") and GLASS_AVAILABLE)

    @objc.python_method
    def _plated(self):
        """Whether a bright desktop turns this row's glass into a panel."""
        return self._glassed() and config.get("glass_on_light") != "glass"

    @objc.python_method
    def _row_dark(self, slot):
        """Whether this row's text should be coloured for a dark ground.

        With a dark panel beneath it the answer is yes even on a white
        desktop: the panel is what the words sit on, not the desktop.
        Left as glass, the desktop is the ground and the words go dark.
        """
        dark = self.dark_flags[slot] if slot < len(self.dark_flags) else True
        return True if dark else self._plated()

    @objc.python_method
    def _kinds_for(self, slot):
        """Which sub-lines this row shows."""
        kinds = self.sub_kinds
        if config.get("romanize_current_only") and slot != SLOT_CURRENT:
            kinds = tuple(k for k in kinds if k != "rom")
        return kinds

    @objc.python_method
    def _metrics(self):
        """Window geometry, sized for the worst case a row can grow to.

        Rows themselves take only the height their own words need — but the
        window has to stay put, so it is cut for the tallest arrangement and
        the playing line is pinned to a fixed centre inside it.
        """
        lyric_h = _line_height(config.get("font_size")) * _max_lines()
        sub_h = _line_height(config.get("sub_font_size"))
        rows = 1 + len(self.sub_kinds)
        row_h = lyric_h + sub_h * len(self.sub_kinds) + LINE_GAP * (rows - 1)
        # The one source of truth for width — labels, slots, pills and the
        # window all have to agree, or the text and its pill drift apart.
        width = self._target_width()
        gap = ROW_GAP + (
            2 * GLASS_PAD_Y if config.get("glass") and GLASS_AVAILABLE else 0
        )
        window_h = BOTTOM_PAD + VISIBLE_ROWS * row_h + 2 * gap + TOP_PAD
        return {
            "lyric_h": lyric_h,
            "sub_h": sub_h,
            "row_h": row_h,
            "width": width,
            "text_w": width - 2 * SIDE_PAD,
            "window_h": window_h,
            # Where the playing line's middle sits, whatever its height.
            "current_center": BOTTOM_PAD + row_h + gap + row_h / 2,
        }

    @objc.python_method
    def set_track_lines(self, texts, subs=()):
        """Remember the whole song, so the window can be sized once.

        Sizing to whichever line happens to be on screen makes the overlay
        jump left and right on every line. One width for the song holds
        still and still fits the longest line.

        `subs` is every pronunciation and translation the song will show.
        They have to be in here: a translation is routinely longer than the
        line it translates — "Say you'll remember me" is 307pt and its
        Korean is 413pt — and a window cut to the lyrics alone leaves them
        nowhere to go. They were simply truncated, under a pill that had
        sized itself correctly, so the glass looked right and the words
        were missing.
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
        self._layout()

    @objc.python_method
    def _measure_track(self):
        """Width of the widest thing the song will draw.

        Each group is measured at the size it is actually drawn in — the
        lyrics at the playing-line size, the sub-lines at theirs — because
        measuring a translation with the big font overstates it by half.
        """
        widest = _widest_at(self.track_texts, config.get("font_size"))
        return max(widest, _widest_at(self.track_subs,
                                      config.get("sub_font_size")))

    @objc.python_method
    def _extend_overflows(self):
        """True when even the whole screen cannot hold the longest line.

        "한 줄로 쭉" promises the line is never cut. When the window has
        already grown to the edge of the screen and the line still does not
        fit, keeping that promise means wrapping — clipping it silently is
        the one outcome the mode exists to avoid.
        """
        if _overflow_mode() != "extend":
            return False
        screen = (self._home_screen() or NSScreen.mainScreen()).visibleFrame()
        room = screen.size.width - 2 * config.get("margin_right")
        # Same formula as _target_width, or the window stops growing at a
        # width this still calls "fits" and the line is quietly cut.
        return _window_for(self.track_extent) > room

    @objc.python_method
    def _target_width(self):
        """Width follows the song — there is nothing useful to set by hand.

        A number in points means nothing next to a song you have not heard
        yet, so the window simply takes what the longest line needs. Only
        the ceiling differs: "extend" may use the whole screen, the other
        modes stop at a share of it and cut or wrap past that.
        """
        screen = (self._home_screen() or NSScreen.mainScreen()).visibleFrame()
        room = screen.size.width - 2 * config.get("margin_right")
        if _overflow_mode() != "extend":
            room *= WIDTH_SHARE

        # Rounded up rather than padded by a couple of points. The slack
        # used to be `+ 2`, and since the text is right-aligned all of it
        # landed on the left: the pill sat 8pt from one edge of the window
        # and 6pt from the other. Rounding buys the same protection against
        # a fractional measurement without putting it all on one side.
        needed = _window_for(self.track_extent)
        return max(MIN_WIDTH, min(needed, room))

    @objc.python_method
    def _layout(self):
        """Place every row from the height its own text actually needs.

        Giving each row the tallest row's height leaves a hole under short
        lines; measuring per row keeps the stack tight and lets one long
        line wrap without dragging the others with it.
        """
        m = self._metrics()
        # In "extend" mode the window stretches to hold the longest line.
        if abs(self.window.frame().size.width - m["width"]) > 1:
            self._resize_window(m)

        heights, boxes = [], []
        for i, slot in enumerate(self.slots):
            row = self.rows[i] if i < len(self.rows) else {}
            cap = (CREDIT_MEASURE_CAP
                   if (row.get("credit") or row.get("muted")) else None)
            if cap is None and self._extend_overflows():
                cap = CREDIT_MEASURE_CAP     # "more than one line", i.e. wrap
            sizes = []
            for key in ("lyric",) + self._kinds_for(i):
                attr = slot[key].attributedStringValue()
                sizes.append((key, _measure(attr, m["text_w"], cap)))
            total = sum(h for _, (_, h) in sizes) + LINE_GAP * (len(sizes) - 1)
            heights.append(max(total, 1.0))
            boxes.append(sizes)

        # A pill reaches GLASS_PAD_Y past its text on both sides, so rows
        # need that much more room or neighbouring pills touch.
        gap = ROW_GAP + (2 * GLASS_PAD_Y if self.slots[0].get("glass") else 0)

        positions = [0.0] * SLOT_COUNT
        positions[SLOT_CURRENT] = m["current_center"] - heights[SLOT_CURRENT] / 2

        y = positions[SLOT_CURRENT] + heights[SLOT_CURRENT] + gap
        for i in range(SLOT_CURRENT - 1, -1, -1):
            positions[i] = y
            y += heights[i] + gap

        y = positions[SLOT_CURRENT] - gap
        for i in range(SLOT_CURRENT + 1, SLOT_COUNT):
            y -= heights[i]
            positions[i] = y
            y -= gap

        # A pill is drawn GLASS_PAD_Y past its text at the top and bottom, so
        # the slot has to own that much extra room — otherwise it clips its
        # own pill. A layer-backed view with an alpha value composites through
        # a buffer the size of its bounds, and what got shaved off was exactly
        # the corners: a 50pt pill came out 40pt tall with its curve cut flat,
        # however large a radius it had been given. Only the box grows; the
        # rows stay where they were, and `layout_pos` still holds the
        # unshifted positions the scroll animation measures against.
        bleed = GLASS_PAD_Y if self.slots[0].get("glass") else 0

        for i, slot in enumerate(self.slots):
            slot["view"].setFrame_(
                NSMakeRect(0, positions[i] - bleed,
                           m["width"], heights[i] + 2 * bleed)
            )
            top = heights[i] + bleed
            for key, (line_w, line_h) in boxes[i]:
                top -= line_h
                slot[key].setFrame_(
                    NSMakeRect(SIDE_PAD, top, m["text_w"], line_h)
                )
                top -= LINE_GAP

        self.layout_pos = positions
        self.layout_box = boxes
        self._fit_glass()

    @objc.python_method
    def _on_config_change(self, key):
        # `None` means everything changed at once — a reset — so nothing is
        # safe to assume still holds.
        if key in ("enabled",):
            return
        if key is None or key in ("font_size", "sub_font_size", "font_family",
                                  "font_bold", "lyric_overflow"):
            self.track_extent = self._measure_track()
        self._rebuild_views()

    # --------------------------------------------------------------- render

    @objc.python_method
    def set_sub_kinds(self, kinds):
        kinds = tuple(k for k in SUB_KINDS if k in kinds)
        if kinds != self.sub_kinds:
            self.sub_kinds = kinds
            self._rebuild_views()

    @objc.python_method
    def show(self):
        # Re-ordering an already-visible window every frame makes the window
        # server restart its work and visibly hitches the scroll.
        if not self.window.isVisible():
            self.window.orderFrontRegardless()
            self._last_assert = time.monotonic()
            return
        # `isVisible` is the window's own opinion. A panel can lose its place
        # on screen — a Space change, a display waking, a full-screen app
        # taking over — and still answer yes, and then nothing ever brings it
        # back. Claiming the front again now and then costs nothing at this
        # rate and heals that on its own.
        now = time.monotonic()
        if now - getattr(self, "_last_assert", 0.0) >= REASSERT_INTERVAL:
            self._last_assert = now
            self.window.setLevel_(OVERLAY_LEVEL)
            self.window.orderFrontRegardless()

    @objc.python_method
    def hide(self):
        self.window.orderOut_(None)

    @objc.python_method
    def text_rects(self):
        """Where each slot's text actually sits, in window coordinates.

        The labels span the full width but the text is right-aligned, so
        sampling the whole row would average in whatever is behind the empty
        left half and pick the wrong scheme.
        """
        rects = []
        for slot in self.slots:
            field = slot["lyric"]
            attr = field.attributedStringValue()
            if attr is None or not attr.length():
                rects.append(None)
                continue
            frame = field.frame()
            slot_frame = slot["view"].frame()
            # No scale factor here. Rows used to be shrunk by a layer
            # transform, and this compensated for it; they carry a real font
            # size per row now, so the frame already tells the truth. Left
            # in, it sampled only the right-hand 72% of the quiet rows — so
            # those two lines routinely read the wrong backdrop and came out
            # in a colour that vanished into it.
            text_w = min(_measure(attr, frame.size.width)[0], frame.size.width)
            if text_w < 1:
                rects.append(None)
                continue
            height = frame.size.height
            mid_y = slot_frame.origin.y + frame.origin.y + frame.size.height / 2
            x = (
                frame.origin.x + frame.size.width - text_w
                if _aligns_right() else frame.origin.x
            )
            rects.append(NSMakeRect(x, mid_y - height / 2, text_w, height))
        return rects

    @objc.python_method
    def set_tempo(self, bpm):
        self.bpm = bpm

    @objc.python_method
    def _flow_speed(self):
        """Cycles per second for the flowing gradient."""
        beats = max(int(config.get("gradient_flow_beats")), 1)
        if config.get("gradient_flow_bpm") and self.bpm:
            # One pass of the palette every N beats, so the colour keeps
            # time with the track instead of drifting against it.
            return self.bpm / 60.0 / beats
        # No tempo for this song. The plain reading of the slider — 100% is
        # one full pass a second — is roughly eight times the BPM-locked
        # rate, so a track whose tempo we could not find used to take off.
        # Assume a middling tempo instead and let the slider lean on that.
        return (ASSUMED_BPM / 60.0 / beats
                * float(config.get("gradient_flow_speed")) / 100.0)

    @objc.python_method
    def _gradient_shape(self):
        """Resolved look for this track: style, angle and colour order."""
        style = config.get("gradient_style")
        if style == "random":
            return palette.random_shape(
                self.album_url or "", config.get("gradient_pool")
            )
        return {
            "style": style,
            "angle": float(config.get("gradient_angle")),
            "rotate": 0,
            "reverse": False,
        }

    @objc.python_method
    def advance_flow(self, elapsed):
        """Slide the flowing gradient along. No-op for the static styles."""
        if not config.get("text_gradient"):
            return
        style = self._gradient_shape()["style"]
        if style not in palette.ANIMATED_STYLES:
            return
        # Each style reads the clock at its own pace — a rotation that
        # matches the flow's cycle speed whips around mechanically.
        speed = self._flow_speed() * palette.STYLE_CLOCK.get(style, 1.0)
        # The exact phase has to be kept apart from the quantised one. Adding
        # onto the rounded value threw away any step smaller than half a
        # notch, so every speed below 1/(2·FLOW_STEPS) cycles per second sat
        # perfectly still — the slider looked broken under about 17%.
        # It also never wraps: fractional per-style clocks would snap at a
        # wrap, and a float loses nothing at these magnitudes for days.
        self.flow_exact = self.flow_exact + elapsed * speed
        stepped = round(self.flow_exact % 1.0, FLOW_ROUND)
        if stepped == self.flow_phase:
            return
        self.flow_phase = stepped
        # Last frame's pattern images will never be asked for again.
        palette.drop_gradient_cache()
        # Only the rows on screen need repainting for a colour-only change.
        self._repaint_colors()

    @objc.python_method
    def set_backdrop(self, dark_flags, album_url):
        """Adapt text colour per line to what is behind each one."""
        changed = dark_flags != self.dark_flags or album_url != self.album_url
        self.dark_flags = dark_flags
        self.album_url = album_url
        if changed:
            self._refresh_text()

    @objc.python_method
    def render(self, idx, rows):
        """`rows` is one dict per slot with 'lyric' and any sub-line keys."""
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
        self._refresh_text()
        if stepped and config.get("animate"):
            self._scroll_up(before)

    @objc.python_method
    def _fit_glass(self):
        """Size each line's pill to the words it sits behind.

        Width comes from the window as it stands, not from the setting —
        in "extend" mode the window has already grown past it.
        """
        text_w = self.window.frame().size.width - 2 * SIDE_PAD
        for i, slot in enumerate(self.slots):
            pill = slot.get("glass")
            if pill is None:
                continue

            row = self.rows[i] if i < len(self.rows) else {}
            cap = (CREDIT_MEASURE_CAP
                   if (row.get("credit") or row.get("muted")) else None)
            if cap is None and self._extend_overflows():
                cap = CREDIT_MEASURE_CAP
            widest = 0.0
            top, bottom = None, None
            for key in ("lyric",) + self._kinds_for(i):
                field = slot[key]
                attr = field.attributedStringValue()
                if attr is None or not attr.length() or not attr.string().strip():
                    continue
                widest = max(widest, min(_measure(attr, text_w, cap)[0],
                                         text_w - 2 * FIELD_INSET))
                frame = field.frame()
                low, high = frame.origin.y, frame.origin.y + frame.size.height
                top = high if top is None else max(top, high)
                bottom = low if bottom is None else min(bottom, low)

            plate = slot.get("plate")
            if widest <= 0 or SLOT_ALPHA[i] <= 0.0:
                pill.setHidden_(True)
                if plate is not None:
                    plate.setHidden_(True)
                continue

            # Judged per row: the desktop behind one line can be white while
            # the line under it lies over something dark.
            over_light = (not (self.dark_flags[i]
                               if i < len(self.dark_flags) else True)
                          and self._plated())
            pill.setHidden_(over_light)
            if plate is not None:
                plate.setHidden_(not over_light)
            width = widest + 2 * GLASS_PAD_X
            height = (top - bottom) + 2 * GLASS_PAD_Y
            # The words stop FIELD_INSET short of the field's edge, so the
            # pill has to start from where the text really is, not from the
            # frame around it.
            x = (
                SIDE_PAD + text_w - FIELD_INSET + GLASS_PAD_X - width
                if _aligns_right()
                else SIDE_PAD + FIELD_INSET - GLASS_PAD_X
            )
            box = NSMakeRect(x, bottom - GLASS_PAD_Y + GLASS_OPTICAL_LIFT,
                             width, height)
            pill.setFrame_(box)
            if plate is not None:
                plate.setFrame_(box)
                plate.layer().setCornerRadius_(
                    min(GLASS_CORNER, height * GLASS_CORNER_MAX_SHARE)
                )
                plate.layer().setBackgroundColor_(
                    NSColor.colorWithCalibratedWhite_alpha_(
                        PLATE_WHITE,
                        max(PLATE_ALPHA, float(config.get("glass_tint_alpha")))
                    ).CGColor()
                )
            # One corner for every pill — see GLASS_CORNER — pulled in only
            # on rows too short to show it. This has to be set on every pass:
            # left alone, the glass keeps its own default of 8, which is the
            # same small corner on a 23pt row and a 99pt one.
            pill.setCornerRadius_(
                min(GLASS_CORNER, height * GLASS_CORNER_MAX_SHARE)
            )

    @objc.python_method
    def _repaint_colors(self):
        """Repaint the paint, touch nothing else.

        The full refresh re-measures and re-lays-out every row; done thirty
        times a second that churn is what read as stutter. A phase change
        moves no glyph, so only the attributed strings need re-setting.
        """
        if not self.rows:
            return
        self._frame_no += 1
        for i, slot in enumerate(self.slots):
            if SLOT_ALPHA[i] <= 0.0:
                continue
            if i != SLOT_CURRENT and self._frame_no % QUIET_ROW_EVERY:
                continue
            row = self.rows[i] if i < len(self.rows) else {}
            dark = self._row_dark(i)
            scale = SLOT_SCALE[i]
            credit = bool(row.get("credit"))
            muted = bool(row.get("muted"))
            slot["lyric"].setAttributedStringValue_(
                self._styled(row.get("lyric", ""), slot["lyric"], dark, scale,
                             main=True, credit=credit, muted=muted)
            )
            for kind in self._kinds_for(i):
                slot[kind].setAttributedStringValue_(
                    self._styled(row.get(kind, ""), slot[kind], dark, scale,
                                 main=False, credit=credit)
                )

    @objc.python_method
    def _refresh_text(self, visible_only=False):
        if not self.rows:
            return
        for i, slot in enumerate(self.slots):
            if visible_only and SLOT_ALPHA[i] <= 0.0:
                continue
            row = self.rows[i] if i < len(self.rows) else {}
            dark = self._row_dark(i)
            scale = SLOT_SCALE[i]
            credit = bool(row.get("credit"))
            muted = bool(row.get("muted"))
            _set_wrapping(slot["lyric"], credit or muted,
                          self._extend_overflows())
            # The sub-lines were never given their settings at all. They kept
            # whatever the field was built with, and fields are reused as
            # lines scroll through the slots — so a pronunciation could be
            # laid out under a rule meant for some earlier line entirely.
            for kind in self._kinds_for(i):
                _set_wrapping(slot[kind], credit, self._extend_overflows())
            slot["lyric"].setAttributedStringValue_(
                self._styled(row.get("lyric", ""), slot["lyric"], dark, scale,
                             main=True, credit=credit, muted=muted)
            )
            for kind in self._kinds_for(i):
                slot[kind].setAttributedStringValue_(
                    self._styled(row.get(kind, ""), slot[kind], dark, scale,
                                 main=False, credit=credit)
                )
            slot["view"].setAlphaValue_(_alpha(i, dark))
        self._layout()

    @objc.python_method
    def _styled(self, text, field, dark_bg, scale, main, credit=False,
                muted=False):
        """`muted` is credit-sized but still painted from the album.

        The stand-in shown when a song has no lyrics is not a lyric and
        should not be set like one — but it is the only thing on screen, so
        it keeps the colour.
        """
        base = config.get("font_size") if main else config.get("sub_font_size")
        if credit or muted:
            base = config.get("sub_font_size")
        size = max(round(base * scale), 8)
        # A sub-line never takes the bold weight, even when the lyrics do.
        # Weight is the cheapest hierarchy there is and it survives any
        # backdrop; matching the lyric's weight threw it away and left the
        # pronunciation shouting as loudly as the words being sung.
        font = _font(size, config.get("font_bold") and (main or muted)
                     and not credit)

        paragraph = NSMutableParagraphStyle.alloc().init()
        paragraph.setAlignment_(
            NSTextAlignmentRight if _aligns_right() else NSTextAlignmentLeft
        )

        stops = palette.gradient_stops(
            dark_bg,
            config.get("gradient_source"),
            config.get("custom_color"),
            self.album_url,
            glass=bool(config.get("glass") and GLASS_AVAILABLE),
        )

        if config.get("text_gradient") and (main or muted) and not credit:
            bounds = field.frame().size
            shape = self._gradient_shape()
            color = palette.gradient_color(
                bounds.width, bounds.height, palette.arrange(stops, shape),
                angle=shape["angle"],
                style=shape["style"],
                phase=self.flow_phase,
            )
        elif main or credit:
            color = palette.solid_color(stops[0])
        else:
            # Pronunciations and translations come off the song's palette so
            # they still belong to the track, but flat and desaturated so the
            # eye reaches the sung line first. It buys the frame rate back
            # too: these were the extra gradient images drawn every tick.
            color = palette.sub_color(
                stops, dark_bg, glass=bool(config.get("glass") and GLASS_AVAILABLE)
            )

        attrs = {
            NSFontAttributeName: font,
            NSForegroundColorAttributeName: color,
            NSParagraphStyleAttributeName: paragraph,
        }

        if not (config.get("glass") and GLASS_AVAILABLE):
            # A soft halo in the opposite tone, with no outline — a stroke
            # reads as a hard black edge and cheapens the text. Light
            # desktops are usually the busy ones, so they get a firmer halo.
            shadow = NSShadow.alloc().init()
            shadow.setShadowColor_(
                NSColor.colorWithCalibratedWhite_alpha_(
                    0.0 if dark_bg else 1.0, 0.45 if dark_bg else 0.85
                )
            )
            shadow.setShadowOffset_(NSMakeSize(0, 0))
            shadow.setShadowBlurRadius_(TEXT_SHADOW_BLUR)
            attrs[NSShadowAttributeName] = shadow

        return NSAttributedString.alloc().initWithString_attributes_(text, attrs)

    @objc.python_method
    def _scroll_up(self, before):
        m = self._metrics()
        # A layer's transform pivots on its anchor point — the centre — so the
        # right edge has to be expressed relative to that, not to the origin.
        anchor_x = m["width"] / 2 - SIDE_PAD
        if not _aligns_right():
            anchor_x = -anchor_x
        anchor_y = 0.0

        for i, slot in enumerate(self.slots):
            layer = slot["view"].layer()
            dark = self.dark_flags[i] if i < len(self.dark_flags) else True

            # Rows are no longer the same height, so the stack cannot slide as
            # one piece. Each row starts where its own text sat a moment ago —
            # one slot lower — and travels to where it belongs now.
            if before and i + 1 < len(before):
                travel = before[i + 1] - self.layout_pos[i]
                if abs(travel) > 0.5:
                    slide = scroll_animation(-travel)
                    slide.setKeyPath_("transform.translation.y")
                    layer.addAnimation_forKey_(slide, "scroll")

            # Each row inherits the look of the slot below it, then settles
            # into its own — so a line grows as it becomes the playing line.
            to_alpha = _alpha(i, dark)
            from_alpha = _alpha(i + 1, dark) if i + 1 < SLOT_COUNT else 0.0
            if from_alpha != to_alpha:
                # Opacity stays on a curve — a spring would overshoot past
                # full brightness and clip.
                fade = CABasicAnimation.animationWithKeyPath_("opacity")
                fade.setFromValue_(from_alpha)
                fade.setToValue_(to_alpha)
                fade.setDuration_(motion_duration())
                fade.setTimingFunction_(_ease())
                layer.addAnimation_forKey_(fade, "fade")

            # The row already draws at its new font size, so start it at the
            # size it looked a moment ago and let it settle. The animation
            # ends on the identity transform — the value AppKit itself keeps
            # — so nothing snaps back once it finishes.
            if i + 1 < SLOT_COUNT:
                ratio = SLOT_SCALE[i + 1] / SLOT_SCALE[i]
                if abs(ratio - 1.0) > 0.001:
                    resize = motion("transform")
                    resize.setFromValue_(
                        NSValue.valueWithCATransform3D_(
                            _scale_about_right(ratio, anchor_x, anchor_y)
                        )
                    )
                    resize.setToValue_(
                        NSValue.valueWithCATransform3D_(CATransform3DIdentity)
                    )
                    layer.addAnimation_forKey_(resize, "resize")


def _measure(attr, max_width, max_lines=None):
    """Real drawn size of a line, wrapping included.

    `attr.size()` reports the width as if the text never wrapped, which
    makes a wrapped line look far wider than it is and pushes the glass
    pill off the screen.
    """
    if attr is None or not attr.length():
        return (0.0, 0.0)
    cap = _max_lines() if max_lines is None else max_lines
    if cap <= 1:
        # Unclamped on purpose: the sliding mode needs to know how far the
        # words actually run. Callers that draw a box clamp it themselves.
        size = attr.size()
        return (size.width, math.ceil(size.height) + 2)

    rect = attr.boundingRectWithSize_options_(
        NSMakeSize(max_width, 10000.0), NSStringDrawingUsesLineFragmentOrigin
    )
    return (min(math.ceil(rect.size.width), max_width),
            math.ceil(rect.size.height) + 2)


def _window_for(extent):
    """Window width that really holds a line of this advance width.

    One place, so `_target_width` and `_extend_overflows` cannot drift: if
    the second one calls a width "fits" that the first one stops growing at,
    the line is cut and nothing wraps to save it.
    """
    return math.ceil(extent + 2 * FIELD_INSET) + 2 * SIDE_PAD


def _widest_at(texts, size):
    """Widest of `texts` drawn at `size`, unwrapped."""
    if not texts:
        return 0.0
    attrs = {NSFontAttributeName: _font(size, config.get("font_bold"))}
    widest = 0.0
    for text in texts:
        if not text or not text.strip():
            continue
        attr = NSAttributedString.alloc().initWithString_attributes_(text, attrs)
        widest = max(widest, attr.size().width)
    return widest


def _overflow_mode():
    """How a lyric wider than the window is handled."""
    mode = config.get("lyric_overflow")
    return mode if mode in ("truncate", "extend", "wrap") else "wrap"


def _max_lines():
    if _overflow_mode() != "wrap":
        return 1
    return max(2, min(int(config.get("lyric_max_lines")), 3))


def _line_height(size):
    """Row height for the font actually in use.

    Script and display faces have far deeper ascenders and descenders than
    the system font, so measuring the system font clips them.
    """
    font = _font(size, config.get("font_bold"))
    extent = font.ascender() - font.descender() + font.leading()
    return math.ceil(max(extent, size * 1.2)) + 2


def _motion_spec():
    """Motion parameters for the chosen reference or saved signature."""
    preset = config.get("motion_preset")
    if preset in MOTION_PRESETS:
        return MOTION_PRESETS[preset]

    if preset.startswith(SAVED_PREFIX):
        name = preset[len(SAVED_PREFIX):]
        for saved in config.get("saved_motions"):
            if saved.get("name") == name:
                return {
                    "kind": "spring",
                    "response": float(saved["response"]),
                    "damping": float(saved["damping"]),
                }

    return {
        "kind": "spring",
        "response": float(config.get("motion_response")),
        "damping": float(config.get("motion_damping")),
    }


def motion(key_path):
    """One transition, shaped like the reference the user picked.

    Apple Music drives its lyrics with a SwiftUI spring, so that branch
    converts response/dampingFraction the way SwiftUI does. YouTube Music
    rides a Material 'emphasized' curve instead — no bounce, just a long
    deceleration tail.
    """
    spec = _motion_spec()

    if spec["kind"] == "ease":
        animation = CABasicAnimation.animationWithKeyPath_(key_path)
        animation.setDuration_(spec["duration"])
        animation.setTimingFunction_(
            CAMediaTimingFunction.alloc().initWithControlPoints____(*spec["control"])
        )
        return animation

    response = max(spec["response"], 0.05)
    animation = CASpringAnimation.animationWithKeyPath_(key_path)
    animation.setMass_(SPRING_MASS)
    animation.setStiffness_((2.0 * math.pi / response) ** 2 * SPRING_MASS)
    animation.setDamping_(4.0 * math.pi * spec["damping"] * SPRING_MASS / response)
    animation.setInitialVelocity_(0.0)
    animation.setDuration_(animation.settlingDuration())
    return animation


def scroll_animation(step):
    """The stack's travel for one line, in the chosen style."""
    spec = _motion_spec()
    if spec["kind"] != "dip":
        animation = motion("transform.translation.y")
        animation.setFromValue_(-step)
        animation.setToValue_(0.0)
        return animation

    values, times, total = _dip_path(step, spec)
    animation = CAKeyframeAnimation.animationWithKeyPath_("transform.translation.y")
    animation.setValues_(values)
    animation.setKeyTimes_(times)
    animation.setDuration_(total)
    return animation


def _dip_path(step, spec):
    """Wind down a little, then release upward and settle.

    A spring cannot wind backwards on its own — the restoring force swamps
    any starting velocity — so the dip is drawn explicitly and the spring is
    integrated from the bottom of it.
    """
    response = max(float(spec["response"]), 0.05)
    stiffness = (2.0 * math.pi / response) ** 2 * SPRING_MASS
    damping = 4.0 * math.pi * float(spec["damping"]) * SPRING_MASS / response
    dip = float(spec["dip"])
    wind = float(spec["wind"]) if dip > 0.01 else 0.0
    settle = motion_duration() - wind
    total = wind + settle

    values, times = [], []

    # Winding back, slowest at the very start so it leaves rest gently.
    for i in range(DIP_FRAMES + 1):
        u = i / DIP_FRAMES
        values.append(-step - dip * (u * u * (3.0 - 2.0 * u)))
        times.append(wind * u / total)

    position = -step - dip
    velocity = 0.0
    dt = 1.0 / 120.0
    elapsed = 0.0
    while elapsed < settle:
        accel = (-stiffness * position - damping * velocity) / SPRING_MASS
        velocity += accel * dt
        position += velocity * dt
        elapsed += dt
        values.append(position)
        times.append((wind + elapsed) / total)

    values.append(0.0)
    times.append(1.0)
    return values, times, total


def motion_duration():
    """How long one transition runs, for the animations that need telling."""
    spec = _motion_spec()
    key = tuple(sorted(spec.items()))
    if _duration_cache.get("key") != key:
        _duration_cache["key"] = key
        total = motion("opacity").duration()
        if spec["kind"] == "dip":
            total += float(spec["wind"])
        _duration_cache["value"] = total
    return _duration_cache["value"]


def _ease():
    return CAMediaTimingFunction.alloc().initWithControlPoints____(
        0.32, 0.72, 0.0, 1.0
    )


def _scale_about_right(scale, anchor_x, anchor_y):
    """Scale a row around its right edge so right-aligned text stays put."""
    return CATransform3DConcat(
        CATransform3DConcat(
            CATransform3DMakeTranslation(-anchor_x, -anchor_y, 0),
            CATransform3DMakeScale(scale, scale, 1.0),
        ),
        CATransform3DMakeTranslation(anchor_x, anchor_y, 0),
    )


def _aligns_right():
    """Lyrics hug whichever side of the screen the overlay sits on."""
    return not config.get("corner").endswith("left")


def _alpha(slot, dark_background):
    return (SLOT_ALPHA if dark_background else SLOT_ALPHA_LIGHT)[slot]


class _PatternField(NSTextField):
    """A label whose pattern colour lines up with the label itself.

    A pattern colour tiles from the origin of whatever context is being
    drawn into, and the gradient image is sized to exactly this field — so
    the phase has to put the image's corner on the field's corner, or the
    ramp wraps somewhere inside the words.

    Which origin that is depends on the view. An ordinary view draws into
    the window's context, so the field's position in the window is the
    answer; a layer-backed one draws into its own layer, where the answer
    is simply zero. These fields are layer-backed, and they were being
    handed the window coordinate: every pattern started SIDE_PAD too far
    right, so the first 20pt of every line came out in the colour from the
    *end* of the ramp and the gradient restarted mid-glyph. At 29pt type
    that lands inside the first character, which is exactly where it showed.
    """

    def drawRect_(self, rect):
        origin = (NSMakePoint(0.0, 0.0) if self.layer() is not None
                  else self.convertPoint_toView_(NSMakePoint(0, 0), None))
        NSGraphicsContext.currentContext().setPatternPhase_(origin)
        objc.super(_PatternField, self).drawRect_(rect)


def _make_label(frame):
    field = _PatternField.alloc().initWithFrame_(frame)
    field.setEditable_(False)
    field.setSelectable_(False)
    field.setBezeled_(False)
    field.setDrawsBackground_(False)
    _set_wrapping(field)
    field.setWantsLayer_(True)
    return field


def _set_wrapping(field, credit=False, overflowing=False):
    """How this one line handles running out of room.

    Credits ignore the overflow setting: a name cut off at "작사 · Kanye…"
    is worth nothing, and at credit size a few extra lines cost little.
    """
    # Every branch sets all four. Fields are reused as lines scroll through
    # the slots, so anything left unset keeps whatever the previous line
    # needed — a row that once held a credit stayed on "unlimited lines",
    # and the next long lyric quietly wrapped inside a box one line tall.
    # The glass pill, measured from the same numbers we thought we had set,
    # then sat around a line that was not the shape we asked for.
    if credit:
        _wrapping(field, wrap=True, lines=CREDIT_MAX_LINES)
        return

    mode = _overflow_mode()
    if mode == "extend" and overflowing:
        # The line is wider than the screen. Wrapping keeps every word;
        # the alternative is losing the end of the line for good.
        _wrapping(field, wrap=True, lines=0)
    elif mode == "wrap":
        # Musical numbers run long; cutting them off loses the line entirely.
        _wrapping(field, wrap=True, lines=_max_lines())
    else:
        # "extend" grows the window instead of moving the words; "truncate"
        # cuts. Either way this is one line and must stay one line.
        _wrapping(field, wrap=False, lines=1)


def _wrapping(field, wrap, lines):
    """Set all four together — see _set_wrapping for why.

    `usesSingleLineMode` stays off even for one-line rows. It sounds like
    the honest way to say "one line", but it swaps the cell onto a path
    that ignores the frame's vertical centring and draws from the top: the
    playing line came out 5pt above its own field, poking through the top
    of its glass. `maximumNumberOfLines = 1` says the same thing and lays
    the line out where the frame actually is.
    """
    cell = field.cell()
    cell.setWraps_(wrap)
    cell.setLineBreakMode_(0 if wrap else 4)   # word wrap : truncate tail
    field.setUsesSingleLineMode_(False)
    field.setMaximumNumberOfLines_(lines)


def _font(size, bold):
    family = config.get("font_family")
    if family:
        suffix = "Bold" if bold else "Regular"
        font = NSFont.fontWithName_size_(f"{family}-{suffix}", size)
        if font is None:
            font = NSFont.fontWithName_size_(family, size)
        if font is not None:
            return font
    weight = NSFontWeightMedium if bold else NSFontWeightRegular
    return NSFont.systemFontOfSize_weight_(size, weight)
