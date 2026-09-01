"""The overlay's proportions, written once.

This is the part of `overlay` that is not a drawing call: how many rows
there are, how loud each one is, how much air a pill keeps around its
words, how wide the window is allowed to get, and what a line does when it
runs out of room. Every one of these numbers was argued about against a
real screen, and several of them carry the argument in a comment. Deriving
them a second time for Windows would mean having the argument again and
losing it differently — the two overlays would drift apart at exactly the
proportions that make this app recognisable.

What is *not* here is measurement. How wide a string is, and how tall a
font's line box is, only the toolkit that will draw it can say. Callers
pass those in.
"""

import math

# Five stacked slots, top to bottom: one off-screen above, prev, current,
# next, one off-screen below. Lines scroll up through them by one step.
SLOT_COUNT = 5
SLOT_CURRENT = 2
VISIBLE_ROWS = 3
MAX_SCROLL_STEP = 3

# Fading toward white loses contrast far faster than fading toward black, so
# the quiet rows have to be held much closer to full strength on light
# desktops.
#
# Raised from 0.42/0.55. Transparency makes a hierarchy against a flat
# desktop and simply dissolves against a photograph — over album art or a
# video the neighbouring lines were not quiet, they were illegible. The
# hierarchy is carried by SLOT_SCALE, which a busy backdrop cannot erase;
# these only need to say "not this one".
SLOT_ALPHA = [0.0, 0.58, 1.0, 0.70, 0.0]
SLOT_ALPHA_LIGHT = [0.0, 0.72, 1.0, 0.82, 0.0]
# The playing line is the big one. This is a real font size per row rather
# than a layer transform — a toolkit owns the layers of its views and will
# reset any transform we set on the next layout pass.
SLOT_SCALE = [0.72, 0.72, 1.0, 0.72, 0.72]

# Credits are set small and in one flat colour, so they can take as many
# lines as they need — a name cut off at "Ludwig Görans…" is worth nothing.
CREDIT_MAX_LINES = 0       # a text field reads 0 as "no limit"
CREDIT_MEASURE_CAP = 99    # measurement only needs "more than one" to wrap

# Sub-line kinds stacked under each lyric, in display order.
SUB_KINDS = ("rom", "trans")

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
# Tinting the glass does not rescue it: the material treats a tint as a hue,
# not as an opacity, and a black tint at full strength over white still
# comes back light. So on a light desktop the row stops being glass and
# becomes a plate: one flat dark rounded rectangle, drawn by us, at a
# darkness we choose. The words then have a night of their own to sit on and
# can keep the full brightness and saturation they have on a dark desktop.
# It reads as a deliberate second material rather than as glass that failed.
PLATE_ALPHA = 0.80
PLATE_WHITE = 0.05

# Padding between the text and the edge of the glass panel.
GLASS_PAD_X = 14
GLASS_PAD_Y = 5
# One corner radius, held constant no matter what the pill does.
#
# The radius used to be derived from the pill's own height, which meant the
# shape changed identity as the text changed: half the height makes a
# stadium, and a stadium's corner is a plain semicircle. Rows then disagreed
# with each other, a one-line row reading as a capsule beside a wrapped row
# that read as a rounded box. A fixed radius is what the system's own glass
# does: the curve belongs to the material, not to the box.
#
# 16 is not a taste call: it is what a real macOS window uses.
# `NSWindow._cornerRadius` reports 16.0, and a screen capture of a window
# corner, fitted, agrees. Windows 11 rounds its own windows at 8 for small
# surfaces and 8–12 for large ones, but this pill is our shape rather than
# the system's, and holding it at 16 on both keeps one product.
GLASS_CORNER = 16.0
# How much of a pill's height the corner may claim. At exactly half, any
# curve whatsoever is a semicircle and the shape is a capsule — the smooth
# corner has nowhere to happen. Backing off leaves a little straight edge
# through the middle of the corner, which is the whole thing you are looking
# at. Only short rows ever hit this; taller pills get the full 16.
GLASS_CORNER_MAX_SHARE = 0.40
# The pill is built from the font's line box, which reserves room under the
# baseline for descenders. Hangul has none, so its ink sits high in that box
# and the words read as lifted inside their own glass. Measured at 29pt:
# 9.50pt of air above the ink against 10.50pt below. Half of that
# difference, applied to the pill, centres it on the ink.
GLASS_OPTICAL_LIFT = 0.5
# What a text cell keeps for itself at each end of the line.
#
# A string's advance width is not what the cell will draw it in: the cell
# reserves this much on the left and on the right, so a field cut to the
# advance truncates the last glyph and the longest line in the song loses
# its final character. Measured as exactly 2.0 at every size, weight and
# script tried on macOS; Qt's QFontMetrics reports a comparable left/right
# bearing, so the same allowance is made on both and the window is cut to
# the same width for the same song.
FIELD_INSET = 2.0

# How often the overlay insists on its place in the window list again.
REASSERT_INTERVAL = 2.0
# The line being sung is the one the eye is on; the rows above and below are
# dimmer and smaller, and their colour drifts slowly. Repainting them on
# every frame cost as much as the line that matters and showed nothing.
QUIET_ROW_EVERY = 3
# The colour gets its own clock. The app's main tick is 10Hz — plenty for
# advancing lyrics, but a colour that jumps ten times a second reads as a
# stutter, not a flow.
#
# 24 rather than 30. Measured over twelve seconds, one animated style cost
# 20% of a core against 4% for a still one — five times, paid continuously
# by a background app somebody leaves open all day. 24 is film's own rate
# and the drop is not visible on a slow colour drift.
FLOW_FPS = 24.0
FLOW_ROUND = 5   # decimals, only so the cache key stays finite
# Stand-in tempo for songs with no BPM, so the colour keeps roughly the
# pace it would have had if we had found one.
ASSUMED_BPM = 110.0


def overflow_mode():
    """How a lyric wider than the window is handled."""
    from .config import config
    mode = config.get("lyric_overflow")
    return mode if mode in ("truncate", "extend", "wrap") else "wrap"


def max_lines():
    from .config import config
    if overflow_mode() != "wrap":
        return 1
    return max(2, min(int(config.get("lyric_max_lines")), 3))


def aligns_right():
    """Lyrics hug whichever side of the screen the overlay sits on."""
    from .config import config
    return not config.get("corner").endswith("left")


def alpha(slot, dark_background):
    return (SLOT_ALPHA if dark_background else SLOT_ALPHA_LIGHT)[slot]


def window_for(extent):
    """Window width that really holds a line of this advance width.

    One place, so the width the window grows to and the width the overflow
    check calls "fits" cannot drift: if the second one passes a width the
    first one stops growing at, the line is cut and nothing wraps to save
    it.
    """
    return math.ceil(extent + 2 * FIELD_INSET) + 2 * SIDE_PAD


def line_height(ascender, descender, leading, size):
    """Row height for the font actually in use.

    Script and display faces have far deeper ascenders and descenders than
    the system font, so measuring the system font clips them. `descender`
    is taken as a positive distance below the baseline.
    """
    extent = ascender + descender + leading
    return math.ceil(max(extent, size * 1.2)) + 2


def corner_radius(height):
    """The pill's corner, pulled in only on rows too short to show it."""
    return min(GLASS_CORNER, height * GLASS_CORNER_MAX_SHARE)


def room_for(screen_width, side_margin):
    """How wide the window may grow before it is off the screen."""
    room = screen_width - 2 * side_margin
    if overflow_mode() != "extend":
        room *= WIDTH_SHARE
    return room


def target_width(extent, screen_width, side_margin):
    """Width follows the song — there is nothing useful to set by hand.

    A number in points means nothing next to a song you have not heard yet,
    so the window simply takes what the longest line needs. Only the ceiling
    differs: "extend" may use the whole screen, the other modes stop at a
    share of it and cut or wrap past that.
    """
    return max(MIN_WIDTH, min(window_for(extent), room_for(screen_width,
                                                           side_margin)))


def extend_overflows(extent, screen_width, side_margin):
    """True when even the whole screen cannot hold the longest line.

    "One long line" promises the line is never cut. When the window has
    already grown to the edge of the screen and the line still does not fit,
    keeping that promise means wrapping — clipping it silently is the one
    outcome the mode exists to avoid.
    """
    if overflow_mode() != "extend":
        return False
    return window_for(extent) > screen_width - 2 * side_margin


def row_gap(glassed):
    """A pill reaches GLASS_PAD_Y past its text on both sides, so rows need
    that much more room or neighbouring pills touch."""
    return ROW_GAP + (2 * GLASS_PAD_Y if glassed else 0)


def window_height(row_h, glassed):
    return BOTTOM_PAD + VISIBLE_ROWS * row_h + 2 * row_gap(glassed) + TOP_PAD


def current_center(row_h, glassed):
    """Where the playing line's middle sits, whatever its height."""
    return BOTTOM_PAD + row_h + row_gap(glassed) + row_h / 2


def stack(heights, row_h, glassed):
    """Bottom edges for all five rows, measured from the window's bottom.

    Rows are not the same height — a wrapped line is twice a plain one — so
    the stack cannot be laid out on a fixed pitch. The playing line is
    pinned to a fixed centre and the others are packed outward from it,
    which is what keeps the sung line still while the rest of the stack
    breathes around it.
    """
    positions = [0.0] * SLOT_COUNT
    gap = row_gap(glassed)
    positions[SLOT_CURRENT] = (current_center(row_h, glassed)
                               - heights[SLOT_CURRENT] / 2)

    y = positions[SLOT_CURRENT] + heights[SLOT_CURRENT] + gap
    for i in range(SLOT_CURRENT - 1, -1, -1):
        positions[i] = y
        y += heights[i] + gap

    y = positions[SLOT_CURRENT] - gap
    for i in range(SLOT_CURRENT + 1, SLOT_COUNT):
        y -= heights[i]
        positions[i] = y
        y -= gap
    return positions


def window_origin(screen, width, height, corner, side_gap, edge_gap):
    """Where the window sits, given a screen rect in bottom-left coordinates.

    `screen` is (x, y, w, h) of the usable area — the part not covered by
    the menu bar and Dock on macOS, or by the taskbar on Windows. Both
    systems can report a work area, so the one formula serves.
    """
    sx, sy, sw, sh = screen
    x = sx + side_gap if corner.endswith("left") else sx + sw - width - side_gap
    y = sy + edge_gap if corner.startswith("bottom") else sy + sh - height - edge_gap
    return x, y


def flow_speed(bpm):
    """Cycles per second for the flowing gradient."""
    from .config import config
    beats = max(int(config.get("gradient_flow_beats")), 1)
    if config.get("gradient_flow_bpm") and bpm:
        # One pass of the palette every N beats, so the colour keeps time
        # with the track instead of drifting against it.
        return bpm / 60.0 / beats
    # No tempo for this song. The plain reading of the slider — 100% is one
    # full pass a second — is roughly eight times the BPM-locked rate, so a
    # track whose tempo we could not find used to take off. Assume a
    # middling tempo instead and let the slider lean on that.
    return (ASSUMED_BPM / 60.0 / beats
            * float(config.get("gradient_flow_speed")) / 100.0)


def gradient_shape(album_url):
    """Resolved look for this track: style, angle and colour order."""
    from .config import config
    from . import colors

    style = config.get("gradient_style")
    if style == "random":
        return colors.random_shape(album_url or "", config.get("gradient_pool"))
    return {
        "style": style,
        "angle": float(config.get("gradient_angle")),
        "rotate": 0,
        "reverse": False,
    }


def fold_backdrop(levels, flags):
    """Fold a fresh brightness reading into the per-row light/dark flags.

    Hysteresis keeps a line from flapping at the midpoint: a row that is
    already calling its backdrop dark needs real brightness before it
    changes its mind, and the other way round.
    """
    flags = list(flags)
    for i, level in enumerate(levels):
        if level is None or i >= len(flags):
            continue
        if flags[i] and level > 0.58:
            flags[i] = False
        elif not flags[i] and level < 0.42:
            flags[i] = True
    return flags
