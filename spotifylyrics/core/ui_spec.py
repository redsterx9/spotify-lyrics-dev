"""What the settings window and the tour are *made of*, said once.

Every list here is content rather than layout: which corners the overlay can
sit in, the nine motion presets and their names, the eleven gradient shapes
and the sentence that explains each one, the sample lyrics the live previews
draw. It is a good half of what somebody actually reads in this app.

None of it is about AppKit or about Qt. Two copies would go out of step the
first time a shape was renamed or a preset retuned, and the two platforms
would then be showing different products to different people — which is the
one thing this port is meant not to do.

The numbers that go with them — how tall a preview row is, how far the
motion sample steps — are here for the same reason: they were chosen by
looking at a screen, and a second guess at them would look like a second
guess.
"""

from .i18n import t


def style_label(code):
    """A gradient style's name in the interface's language."""
    for entry in GRADIENT_STYLES:
        if entry[0] == code:
            return t(entry[1], entry[2])
    return code


def motion_name(entry):
    """The label for one preset row, in the interface's language."""
    _code, ko, en = entry
    return t(ko, en)


def app_version():
    """The running build's version, read from the package where there is one.

    It used to be spelled out beside the code as well as in the build
    recipe, so the About line could — and would — disagree with the app it
    was describing.
    """
    from . import updates
    return updates.current_version() or "dev"


def ONLINE_ENGINE():
    return t("온라인 번역기 (기본)", "Online translator (default)")


MOTION_PRESETS = [
    ("apple", "애플 뮤직", "Apple Music"),
    ("youtube", "유튜브 뮤직", "YouTube Music"),
    ("snap", "탁", "Snap"),
    ("glide", "고르게", "Glide"),
    ("drift", "느리게 내려앉기", "Drift"),
    ("overshoot", "올라갔다 내려오기", "Overshoot"),
    ("bounce", "통통 튀기", "Bounce"),
    ("dip", "되돌렸다 올라오기", "Wind up"),
    ("hold", "멈췄다 가기", "Hold, then go"),
    ("custom", "직접 설정", "Custom"),
]

# The moving sample on the 움직임 tab: one stack of rows, stepped on a
# timer, driven by the overlay's own animations so what you see here is
# literally what the lyrics will do.
MOTION_STEP = 40
# The top row used to start flush against the popup above it, so the sample
# read as spilling out of the control rather than sitting under it.
MOTION_TOP_PAD = 16
MOTION_DEMO_H = 3 * MOTION_STEP + 12 + MOTION_TOP_PAD
MOTION_ROW_ALPHA = [0.42, 1.0, 0.55, 0.0]
MOTION_ROW_SCALE = [0.72, 1.0, 0.72, 0.72]
MOTION_BASE_SIZE = 21
MOTION_SAMPLE = [
    "Don't go crying 울지 마요",
    "君の名前を呼ぶよ",
    "밤하늘에 별이 쏟아지고",
    "You're on your own in the real world",
]

CORNERS = [
    ("top-right", "오른쪽 위", "Top right"),
    ("top-left", "왼쪽 위", "Top left"),
    ("bottom-right", "오른쪽 아래", "Bottom right"),
    ("bottom-left", "왼쪽 아래", "Bottom left"),
]

# Order of the tabs, so code can name one without naming its label.
LYRICS_TAB, LOOK_TAB, GENERAL_TAB = 0, 1, 2
# The toolbar carries the tabs now. A centred NSTabView pill is what
# System Preferences looked like in 2013; every settings window Apple ships
# today puts its sections in the toolbar, and the window reads a decade
# younger for the change.
TAB_IDS = ("lyrics", "look", "general")
TAB_SYMBOLS = {
    "lyrics": "quote.bubble",
    "look": "paintpalette",
    "general": "gearshape",
}

# How small and how large 번역·발음 크기 may go. The slider and the size that
# follows 가사 크기 read the same pair, so the linked value can never land
# somewhere the slider has no room to show it.
SUB_SIZE_RANGE = (8, 24)

DEMO_ROW_H = 36
DEMO_WRAP_ROW_H = 62      # room for a line that folds onto a second row
DEMO_LINE_GAP = 2         # matches the overlay's LINE_GAP
DEMO_GROUP_ROW_H = 78     # a lyric with a pronunciation and a translation
DEMO_PILL_PAD_X = 12
DEMO_PILL_PAD_Y = 4
DEMO_EDGE = 14            # keeps the pill clear of the panel edge
DEMO_LINES = [
    ("La, la, la-la (yeah)", 15, 0.45),
    ("Wait 'til I get my money right", 22, 1.0),
    ("I had a dream I could buy my way to Heaven", 15, 0.55),
]
LONG_LINE = [(
    "And the phantom of the opera is there inside my mind 오페라의 유령",
    20, 1.0,
)]
# Credits carry a scale, not a point size: they follow 번역·발음 크기 the way
# the overlay does. The middle one is deliberately long — that is the case
# worth seeing.
CREDIT_LINES = [
    ("작곡 · Kanye West", 0.72, 0.8),
    ("작사 · Ludwig Göransson / Donald Glover / Kanye Omari West / "
     "Aldo Nova / Jeff Bhasker / Mike Dean", 1.0, 1.0),
    ("♪ Can't Tell Me Nothing", 0.72, 0.55),
]
CREDIT_ROW_H = 44

# Widest first: "extend" is the one that never loses a word, so it reads
# as the default choice rather than the exotic one.
OVERFLOW_MODES = [
    ("extend", "한 줄로 쭉 늘리기", "One long line"),
    ("wrap", "줄바꿈 (아래로)", "Wrap onto the next line"),
    ("truncate", "자르기", "Cut with an ellipsis"),
]

GRADIENT_SOURCES = [
    ("album", "앨범 커버에서 뽑기", "The album art"),
    ("auto", "흑백 (배경에 맞춰)", "Black and white, to suit the screen"),
    ("custom", "직접 고른 색", "A colour you pick"),
]

# The first entry is not a shape but "let the song decide"; it is stored as
# gradient_style when more than one shape is ticked, and never listed.
GRADIENT_STYLES = [
    ("random", "무작위 (곡마다 다르게)", "Random (a different one each song)"),
    ("linear", "선형 — 한쪽에서 다른 쪽으로", "Linear — one side to the other"),
    ("radial", "방사형 — 가운데서 퍼짐", "Radial — out from the middle"),
    ("flow", "흐름 — 색이 옆으로 흘러감", "Flow — colour drifts sideways"),
    ("spin", "회전 — 색은 그대로, 축이 돌아감", "Spin — the axis turns"),
    ("pulse", "맥박 — 가운데서 계속 번져 나감", "Pulse — swells from the centre"),
    ("orbit", "떠다님 — 색 덩어리가 천천히 돎", "Orbit — a blob circles slowly"),
    ("breathe", "숨쉬기 — 색이 모였다 퍼짐", "Breathe — colours gather and part"),
    ("aurora", "오로라 — 빛 덩어리들이 제멋대로 떠다님",
     "Aurora — lights drift on their own paths"),
    ("shimmer", "반짝임 — 빛줄기가 스쳐 지나감", "Shimmer — a band sweeps across"),
    ("wave", "물결 — 흐르면서 좌우로 일렁임", "Wave — flows and leans"),
]

# Only these read the angle; the ones that spread from a centre have no
# direction to set.
ANGLED_STYLES = ("linear", "flow", "spin", "breathe", "shimmer", "wave")

# The line the pronunciation preview is built from. Japanese on purpose:
# it is the script where a reading is least guessable from the characters,
# so the sample shows what the feature is actually for.
READING_SAMPLE = "君の名前を呼ぶよ"
