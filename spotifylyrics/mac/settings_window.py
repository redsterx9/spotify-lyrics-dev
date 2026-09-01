"""Preferences window for the lyrics overlay.

Grouped into tabs with plain-language labels, since this ships to people who
did not write it and should not have to guess what a control does.
"""

import math

import objc
from AppKit import (
    NSAlert,
    NSImageView,
    NSAlertFirstButtonReturn,
    NSAppearanceNameAqua,
    NSAppearanceNameDarkAqua,
    NSBezierPath,
    NSApp,
    NSBackingStoreBuffered,
    NSButton,
    NSButtonTypeSwitch,
    NSColor,
    NSColorWell,
    NSComboBox,
    NSFont,
    NSFontAttributeName,
    NSFontManager,
    NSForegroundColorAttributeName,
    NSGraphicsContext,
    NSImage,
    NSMakePoint,
    NSMakeRect,
    NSMakeSize,
    NSPopUpButton,
    NSScrollView,
    NSSlider,
    NSSwitch,
    NSNoTabsNoBorder,
    NSTabView,
    NSTabViewItem,
    NSToolbar,
    NSToolbarItem,
    NSMutableParagraphStyle,
    NSParagraphStyleAttributeName,
    NSLineBreakByTruncatingTail,
    NSStringDrawingUsesLineFragmentOrigin,
    NSTextAlignmentCenter,
    NSTextAlignmentLeft,
    NSTextAlignmentRight,
    NSTextField,
    NSView,
    NSWindow,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskMiniaturizable,
    NSWindowStyleMaskTitled,
    NSWindowToolbarStylePreference,
)
from AppKit import NSWorkspace
from Foundation import (NSAttributedString, NSObject, NSTimer, NSURL,
                        NSValue)
from Quartz import CABasicAnimation, CATransform3DIdentity

from ..core.config import (
    COMMON_LANGUAGES,
    native_name,
    LANGUAGES,
    match_language,
    config,
)
from ..core.i18n import t
from . import overlay as overlay_mod
from .overlay import (GLASS_AVAILABLE, GLASS_CORNER, GLASS_CORNER_CURVE,
                      GLASS_CORNER_MAX_SHARE, SAVED_PREFIX, _overflow_mode)
from ..core import textproc, updates
from . import backdrop_impl as backdrop
from . import launcher_impl as launcher
from . import palette, sources

WIDTH = 560
HEIGHT = 620
PAD = 22
ROW_H = 30
# Wide enough for the longest English label at two indents. Korean says
# most of these in fewer characters, so it was sized for the wrong language.
LABEL_W = 215
# A switch is 50pt wide and its label is often 30pt. Sending both to the
# ends of a 215pt column left a hand's width of nothing between the words
# and the thing they name, and the eye had to cross it on every row. A
# switch now sits just past its own label instead; sliders and popups still
# line up on the column, because those are what a straight edge is for.
SWITCH_GAP = 14
INDENT = 20        # one step of "this belongs to the line above"
CARD_PAD = 14      # breathing room inside a group's panel
CARD_RADIUS = 10
CARD_GAP = 18      # between one group and the next
HEADER_H = 26      # the small label that names a group
VALUE_W = 52
PREVIEW_SIZE = 14
PREVIEW_SAMPLE = "Don't go crying 울지 마요"
PREVIEW_TEXT_SIZE = 26
PREVIEW_KEYS = {
    "font_family", "font_size", "font_bold", "text_gradient",
    "gradient_style", "gradient_angle", "gradient_source", "custom_color",
    # The samples also carry the pill, the side they sit on, and what goes
    # under each line — every one of those has to redraw them.
    "glass", "corner", "lyric_overflow", "lyric_max_lines",
    "translate_enabled", "romanize_enabled", "target_lang",
    "sub_font_size", "glass_clear", "glass_tint_alpha",
}

# What each preset looks like on the two curve sliders, so switching presets
# leaves them somewhere sensible to keep adjusting from.
# Where each preset leaves the two curve sliders, so switching to one and
# then nudging starts from somewhere that matches what you just heard.
MOTION_SHAPES = {
    "apple": (0.42, 0.72),
    "youtube": (0.68, 1.00),
    "snap": (0.20, 1.00),
    "glide": (0.52, 1.00),
    "drift": (0.95, 1.00),
    "overshoot": (0.45, 0.55),
    "bounce": (0.55, 0.30),
    "dip": (0.50, 0.97),
    "hold": (0.62, 1.00),
}


def style_label(code):
    """A gradient style's name in the interface's language."""
    for entry in GRADIENT_STYLES:
        if entry[0] == code:
            return t(entry[1], entry[2])
    return code


def motion_name(entry):
    """The label for one preset row, in the interface's language."""
    code, ko, en = entry
    return t(ko, en)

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

def app_version():
    """The running build's version, read from the bundle where there is one.

    It used to be spelled out here as well as in setup.py, so the About line
    could — and would — disagree with the app it was describing.
    """
    return updates.current_version() or "dev"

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

def ONLINE_ENGINE():
    return t("온라인 번역기 (기본)", "Online translator (default)")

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


class SettingsWindow(NSObject):
    def init(self):
        self = objc.super(SettingsWindow, self).init()
        if self is None:
            return None
        self.controls = {}
        self.value_labels = {}
        self.lang_boxes = {}
        self.rom_boxes = {}
        self.style_boxes = {}
        self.style_labels = {}
        self.demos = []
        self.motion_demos = []
        self.preview_phase = 0.0
        self.advanced_open = False
        self._build()
        config.subscribe(self._on_config_change)
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1 / 20.0, self, "advancePreview:", None, True
        )
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1.9, self, "stepMotionDemo:", None, True
        )
        return self

    # ---------------------------------------------------------------- build

    @objc.python_method
    def _build(self):
        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, WIDTH, HEIGHT),
            NSWindowStyleMaskTitled
            | NSWindowStyleMaskClosable
            | NSWindowStyleMaskMiniaturizable,
            NSBackingStoreBuffered,
            False,
        )
        window.setTitle_(t("가사 오버레이 설정", "Lyrics Overlay Settings"))
        window.setReleasedWhenClosed_(False)

        window.setContentView_(self._make_tab_view())
        self._install_toolbar(window)
        window.center()
        # Built at launch but not shown; activating the app would otherwise
        # pull this forward alongside whatever the user actually opened.
        window.orderOut_(None)
        self.window = window
        self._sync_enabled_states()

    @objc.python_method
    def _make_tab_view(self):
        """The pages, with no tab strip of their own — the toolbar has it."""
        tabs = NSTabView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, HEIGHT))
        tabs.setTabViewType_(NSNoTabsNoBorder)
        for title, populate in self._tab_specs():
            tabs.addTabViewItem_(self._make_tab(title, populate))
        return tabs

    @objc.python_method
    def _install_toolbar(self, window):
        toolbar = NSToolbar.alloc().initWithIdentifier_("settings")
        toolbar.setDelegate_(self)
        toolbar.setAllowsUserCustomization_(False)
        toolbar.setSelectedItemIdentifier_(TAB_IDS[0])
        window.setToolbar_(toolbar)
        # Centres the items and drops the title, the way the system's own
        # settings windows are laid out. Missing on macOS 10, where the
        # toolbar simply renders in the older style.
        try:
            window.setToolbarStyle_(NSWindowToolbarStylePreference)
        except AttributeError:      # pragma: no cover - older macOS
            pass
        self.toolbar = toolbar

    # ------------------------------------------------------ toolbar source

    def toolbarAllowedItemIdentifiers_(self, toolbar):
        return list(TAB_IDS)

    def toolbarDefaultItemIdentifiers_(self, toolbar):
        return list(TAB_IDS)

    def toolbarSelectableItemIdentifiers_(self, toolbar):
        return list(TAB_IDS)

    def toolbar_itemForItemIdentifier_willBeInsertedIntoToolbar_(
            self, toolbar, identifier, inserting):
        index = TAB_IDS.index(identifier)
        title = self._tab_specs()[index][0]
        item = NSToolbarItem.alloc().initWithItemIdentifier_(identifier)
        item.setLabel_(title)
        item.setPaletteLabel_(title)
        icon = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            TAB_SYMBOLS[identifier], title
        )
        if icon is not None:
            item.setImage_(icon)
        item.setTarget_(self)
        item.setAction_("selectTab:")
        return item

    def selectTab_(self, sender):
        identifier = sender.itemIdentifier()
        if identifier in TAB_IDS:
            self.window.contentView().selectTabViewItemAtIndex_(
                TAB_IDS.index(identifier)
            )

    @objc.python_method
    def _rebuild_tabs(self):
        """Redraw the tabs after the contents change, staying put.

        Folding a group open rebuilds the page under the user's cursor, so
        the scroll position has to survive — landing back at the top would
        lose the very control they just reached for.
        """
        tabs = self.window.contentView()
        selected = tabs.indexOfTabViewItem_(tabs.selectedTabViewItem())
        offsets = [
            _scroll_offset(tabs.tabViewItemAtIndex_(i).view())
            for i in range(tabs.numberOfTabViewItems())
        ]

        self.controls = {}
        self.value_labels = {}
        self.lang_boxes = {}
        self.rom_boxes = {}
        self.style_boxes = {}
        self.style_labels = {}
        self.demos = []
        self.motion_demos = []

        fresh = self._make_tab_view()
        self.window.setContentView_(fresh)
        if 0 <= selected < fresh.numberOfTabViewItems():
            fresh.selectTabViewItemAtIndex_(selected)
        # The clip view is not its final size until the window has laid the
        # new tab view out, and restoring against a stale size lands short.
        fresh.layoutSubtreeIfNeeded()
        for i, offset in enumerate(offsets):
            if i < fresh.numberOfTabViewItems():
                _restore_scroll(fresh.tabViewItemAtIndex_(i).view(), offset)
        self._sync_enabled_states()

    @objc.python_method
    def _tab_specs(self):
        return (
            (t("가사", "Lyrics"), self._tab_lyrics),
            (t("모양", "Look"), self._tab_look),
            (t("일반", "General"), self._tab_general),
        )

    @objc.python_method
    def _make_tab(self, title, populate):
        builder = _Builder(WIDTH - 24)
        populate(builder)
        self.value_labels.update(builder.value_labels)
        self.demos.extend(builder.demos)
        self.motion_demos.extend(builder.motion_demos)

        scroll = NSScrollView.alloc().initWithFrame_(
            NSMakeRect(0, 0, WIDTH - 24, HEIGHT - 60)
        )
        scroll.setHasVerticalScroller_(True)
        scroll.setDrawsBackground_(False)
        scroll.setDocumentView_(builder.finish())

        item = NSTabViewItem.alloc().initWithIdentifier_(title)
        item.setLabel_(title)
        item.setView_(scroll)
        return item

    # ------------------------------------------------------------------ tabs

    @objc.python_method
    def _tab_general(self, b):
        b.section(t("오버레이", "Overlay"))
        self.controls["enabled"] = b.switch(
            t("가사 표시", "Show lyrics"),
            config.get("enabled"), self, "toggleEnabled:",
        )
        b.note(t("끄면 가사만 사라지고 앱은 메뉴 막대에 남아 있습니다.",
                 "Turns the words off. The app stays in the menu bar."))

        self.controls["launch_at_login"] = b.switch(
            t("로그인할 때 자동으로 켜기", "Open at login"),
            launcher.is_enabled(), self, "toggleLaunch:",
        )
        self.controls["show_dock_icon"] = b.switch(
            t("Dock에 아이콘 표시", "Show in the Dock"),
            config.get("show_dock_icon"), self, "toggleDock:",
        )
        b.note(t("보통은 메뉴 막대 ♪ 아이콘만으로 충분합니다. 막대가 가득 차서 "
                 "♪ 가 안 보일 때 Dock 아이콘을 켜세요.",
                 "The ♪ in the menu bar is usually enough. Turn on the Dock "
                 "icon if the menu bar is too full to show it."))

        b.section(t("어디서 읽을지", "Where the music is"))
        self.controls["player"] = b.popup(
            t("재생 중인 앱", "Player"),
            [t("자동", "Whichever is playing"), "Spotify",
             t("음악", "Music")],
            {"auto": 0, "spotify": 1, "music": 2}.get(config.get("player"), 0),
            self, "changePlayer:",
        )
        b.note(t("자동은 지금 재생 중인 쪽을 따라갑니다. 음악 앱에는 앨범 커버 "
                 "주소가 없어서 글자 색은 기본 팔레트를 씁니다.",
                 "Whichever is playing follows the one that is. The Music "
                 "app hands out no artwork URL, so the words there are "
                 "coloured from the default palette."))

        b.section(t("자리", "Placement"))
        screens = _screen_names()
        if len(screens) > 1:
            self.controls["screen"] = b.popup(
                t("어느 화면에", "Which display"),
                [t("메뉴 막대가 있는 화면", "The one with the menu bar")] + screens,
                (screens.index(config.get("screen")) + 1
                 if config.get("screen") in screens else 0),
                self, "changeScreen:",
            )
            self._screens = screens
        self.controls["corner"] = b.popup(
            t("화면 어느 쪽에", "Corner"),
            [t(ko, en) for _, ko, en in CORNERS],
            [code for code, _, _ in CORNERS].index(config.get("corner")),
            self, "changeCorner:",
        )
        self.controls["margin_top"] = b.slider(
            t("위아래 여백", "Space above or below"), 0, 200,
            config.get("margin_top"), self, "changeMarginTop:",
            key="margin_top", unit="pt", indent=INDENT,
        )
        self.controls["margin_right"] = b.slider(
            t("좌우 여백", "Space from the side"), 0, 200,
            config.get("margin_right"), self, "changeMarginRight:",
            key="margin_right", unit="pt", indent=INDENT,
        )
        b.note(t("가로 폭은 설정할 것이 없습니다 — 곡의 가장 긴 가사에 맞춰 "
                 "저절로 정해집니다. 왼쪽 모서리를 고르면 가사도 왼쪽으로 "
                 "정렬됩니다.",
                 "There is no width to set — the window takes what the song's "
                 "longest line needs. Choosing a left corner aligns the "
                 "words left as well."))

        b.section(t("언어", "Language"))
        self.controls["ui_language"] = b.popup(
            t("이 창의 언어", "This window"),
            [t("맥 설정 따라가기", "Follow the Mac"), "한국어", "English"],
            {"": 0, "ko": 1, "en": 2}.get(config.get("ui_language"), 0),
            self, "changeUILanguage:",
        )
        b.note(t("가사를 어떤 언어로 번역할지는 '가사' 탭에서 정합니다.",
                 "Which language lyrics are translated into is on the "
                 "Lyrics tab."))

        b.section(t("앱", "About"))
        # Offered only when this build has somewhere to ask. Left on with no
        # feed behind it, the switch promised a check that could not happen.
        if updates.configured():
            self.controls["auto_update"] = b.switch(
                t("새 버전이 나오면 알려주기", "Tell me about new versions"),
                config.get("auto_update"), self, "toggleAutoUpdate:",
            )
            b.note(t("하루에 한 번 확인합니다. 받은 앱이 같은 개발자의 서명을 "
                     "갖고 있을 때만 설치합니다.",
                     "Checked once a day. A download is only installed when "
                     "it carries the same developer's signature as this app."))

        b.buttons(
            t("둘러보기", "The tour"),
            [(t("처음부터 다시 보기", "Show it again"), "replayTutorial:")],
            self,
        )
        b.buttons(
            t("설정", "Settings"),
            [(t("모두 기본값으로", "Reset everything"), "resetSettings:")],
            self,
        )
        b.note(t("바꾼 것을 전부 처음 상태로 되돌립니다. 저장한 움직임과 "
                 "'내가 아는 언어' 도 함께 초기화됩니다.",
                 "Puts every setting back the way it shipped, including "
                 "saved motions and the languages you marked as known."))
        b.note(t(f"버전 {app_version()}\n"
                 "문제가 생기면 기록이 ~/Library/Logs/SpotifyLyrics.log 에 남습니다.",
                 f"Version {app_version()}\n"
                 "If something goes wrong, the log is at "
                 "~/Library/Logs/SpotifyLyrics.log"))

    @objc.python_method
    def _tab_lyrics(self, b):
        """What is shown, in the order you meet it."""
        b.section(t("한 곡이 이렇게 보입니다", "A song looks like this"))
        self.lyric_demo = b.demo(DEMO_LINES)
        b.note(t("아래를 바꾸면 이 예시가 그대로 따라 바뀝니다.",
                 "Change anything below and this follows along."))

        b.section(t("가사 아래에 함께 보여줄 것", "Underneath each line"))
        self.controls["translate_enabled"] = b.switch(
            t("번역", "Translation"),
            config.get("translate_enabled"), self, "toggleTranslate:",
        )
        self.controls["target_lang"] = b.popup(
            t("번역할 언어", "Into"), [native_name(c) for c, _ in LANGUAGES],
            [code for code, _ in LANGUAGES].index(config.get("target_lang")),
            self, "changeTargetLang:", indent=INDENT,
        )
        models = textproc.local_models()
        self.controls["translate_model"] = b.popup(
            t("번역기", "Translator"), [ONLINE_ENGINE()] + models,
            ([""] + models).index(config.get("translate_model"))
            if config.get("translate_model") in ([""] + models) else 0,
            self, "changeTranslateModel:", indent=INDENT,
        )
        self._local_models = models
        if models:
            b.note(t("내 컴퓨터의 모델은 곡 전체를 읽고 옮겨서 훨씬 자연스럽습니다. "
                     "곡이 바뀔 때 몇 초 걸리고, 그동안은 가사만 나옵니다.",
                     "A model on your Mac reads the whole song before it "
                     "translates, which is a different order of quality. It "
                     "takes a few seconds per song; the words show meanwhile."),
                   indent=INDENT)
        else:
            b.note(t("온라인 번역기는 가사를 한 줄씩 옮기느라 문맥을 놓칩니다. "
                     "Ollama(ollama.com)를 깔고 모델을 하나 받아두면 여기 목록에 "
                     "뜨고, 곡 전체를 읽고 옮깁니다.",
                     "The online translator goes line by line and loses the "
                     "sense of a song. Install Ollama (ollama.com) and pull a "
                     "model and it appears here, reading the whole song."),
                   indent=INDENT)

        # The online translator is an endpoint Google does not publish and
        # does throttle. When it shuts, every line under every lyric goes
        # blank — which used to be the only thing anybody was told about it.
        trouble = textproc.last_error()
        if trouble == textproc.ERROR_LIMIT:
            b.note(t("지금 온라인 번역기가 요청을 거절하고 있습니다. 잠시 뒤 "
                     "저절로 다시 시도합니다. 자주 겪는다면 Ollama 를 쓰는 "
                     "쪽이 확실합니다.",
                     "The online translator is turning requests away right "
                     "now. It retries on its own shortly. If you hit this "
                     "often, a local model is the dependable answer."),
                   indent=INDENT)
        elif trouble == textproc.ERROR_OFFLINE:
            b.note(t("온라인 번역기에 닿지 못했습니다. 인터넷 연결을 "
                     "확인해 주세요.",
                     "The online translator could not be reached. Check the "
                     "network connection."), indent=INDENT)

        self.controls["romanize_enabled"] = b.switch(
            t("읽는 법 (로마자)", "Pronunciation"),
            config.get("romanize_enabled"), self, "toggleRomanize:",
        )
        self.controls["romanize_current_only"] = b.switch(
            t("지금 부르는 줄에만", "Only on the line being sung"),
            config.get("romanize_current_only"), self,
            "toggleRomCurrentOnly:", indent=INDENT,
        )
        self.reading_demo = b.demo(
            [(READING_SAMPLE, 20, 1.0), ("", 13, 0.7), ("", 13, 0.7)],
            row_h=DEMO_GROUP_ROW_H, group=True,
        )
        b.note(t("%d개 언어에서 됩니다 — 일본어·중국어·한국어는 정밀하게, "
                 "나머지는 대략적으로." % len(textproc.available_romanizers()),
                 "Works for %d languages — carefully for Japanese, Chinese "
                 "and Korean, roughly for the rest."
                 % len(textproc.available_romanizers())))

        b.section(t("내가 아는 언어", "Languages you already read"))
        b.note(t("여기 체크한 언어로 된 노래에는 번역도 읽는 법도 붙지 않습니다.",
                 "Songs in these get neither a translation nor a "
                 "pronunciation guide."))
        known = set(config.get("skip_langs"))
        for code in COMMON_LANGUAGES + [c for c in known
                                        if c not in COMMON_LANGUAGES]:
            self.lang_boxes[code] = b.checkbox(
                native_name(code), code in known, self, "toggleSkipLang:"
            )
        self.controls["lang_search"] = b.combo(
            t("언어 찾아서 추가", "Add another"),
            [native_name(c) for c, _ in LANGUAGES], self, "addKnownLang:",
        )

        b.section(t("창보다 긴 가사", "Lines too long for the window"))
        self.controls["lyric_overflow"] = b.popup(
            t("긴 가사는", "Long lines"),
            [t(ko, en) for _, ko, en in OVERFLOW_MODES],
            [code for code, _, _ in OVERFLOW_MODES].index(_overflow_mode()),
            self, "changeOverflow:",
        )
        self.controls["lyric_max_lines"] = b.slider(
            t("몇 줄까지", "At most"), 2, 3,
            max(2, config.get("lyric_max_lines")), self, "changeMaxLines:",
            key="lyric_max_lines", unit=t("줄", " lines"), indent=INDENT,
        )
        self.overflow_demo = b.demo(
            LONG_LINE, row_h=DEMO_WRAP_ROW_H, follow_overflow=True
        )
        b.note(t("한 줄로 쭉 — 창이 가사에 맞춰 늘어납니다. 화면보다 긴 줄은 "
                 "그때만 줄바꿈합니다.\n"
                 "줄바꿈 — 아래로 넘겨 보여줍니다. 뮤지컬 곡에 좋습니다.\n"
                 "자르기 — 넘치는 부분을 … 로 자릅니다.",
                 "One long line — the window grows to fit. A line wider than "
                 "the screen wraps, but only then.\n"
                 "Wrap — carries on underneath. Good for show tunes.\n"
                 "Cut — ends the line with an ellipsis."))

        b.section(t("가사가 넘어가는 시점", "Timing"))
        track = sources.now_playing()
        self.controls["sync_offset"] = b.slider(
            t("가사를 앞당기기", "Shift lyrics earlier"), -3000, 3000,
            round(config.sync_offset_for(track) * 1000), self,
            "changeSyncOffset:", key="sync_offset", unit="ms",
        )
        self.sync_note = b.live_note(_sync_target_text())
        b.note(t("가사가 노래보다 늦으면 오른쪽으로, 빠르면 왼쪽으로 미세요. "
                 "맞춘 값은 그 곡에 저장되고, 다음에 같은 곡을 틀면 그대로 "
                 "적용됩니다. 아무것도 재생 중이 아닐 때 옮기면 기억해 둔 값이 "
                 "없는 모든 곡의 기본값이 됩니다.",
                 "Drag right if the words arrive late, left if they arrive "
                 "early. What you set is remembered for that song and comes "
                 "back with it. Move it while nothing is playing and it "
                 "becomes the default for songs with no setting of their own."))
        remembered = len(config.get("sync_offsets") or {})
        if remembered:
            b.buttons(
                t(f"기억한 곡 {remembered}개", f"{remembered} songs remembered"),
                [(t("모두 잊기", "Forget them all"), "forgetOffsets:")], self,
            )

        b.section(t("곡이 끝난 뒤", "After the last line"))
        self.controls["show_credits"] = b.switch(
            t("크레딧 보여주기", "Roll the credits"),
            config.get("show_credits"), self, "toggleCredits:",
        )
        self.credits_demo = b.demo(
            CREDIT_LINES, row_h=CREDIT_ROW_H, credit=True
        )
        b.note(t("가사보다 작게, 단색으로 나오고 이름이 길면 몇 줄이든 나눠 "
                 "보여줍니다. 크레딧이 없는 곡은 곡 제목과 아티스트로 "
                 "마무리합니다.",
                 "Set small and in one flat colour, and a long list of names "
                 "takes as many lines as it needs. Songs without credits "
                 "close on the title and artist."))

    @objc.python_method
    def _tab_look(self, b):
        """Type, colour, glass and motion — all one question: how it looks."""
        b.section(t("미리보기", "Preview"))
        # A plain text field used to stand here, and this is the tab that
        # owns the glass settings — you could turn the glass off, change its
        # tint, and the preview above never showed any of it. The same demo
        # row the 가사 tab uses draws the pill exactly as the overlay does,
        # so what this shows is what the switches below actually do.
        self.look_demo = b.demo([(PREVIEW_SAMPLE, PREVIEW_TEXT_SIZE, 1.0)])

        b.section(t("글자", "Type"))
        families = [""] + sorted(
            NSFontManager.sharedFontManager().availableFontFamilies()
        )
        current = config.get("font_family")
        index = families.index(current) if current in families else 0
        self.controls["font_family"] = b.popup(
            t("글꼴", "Typeface"),
            [t("시스템 기본", "System")] + families[1:], index,
            self, "changeFontFamily:",
        )
        _preview_font_menu(self.controls["font_family"], families)
        self._families = families
        b.note(t("목록의 이름은 그 글꼴로 그려집니다. 눌러서 훑어보세요.",
                 "Each name is drawn in its own face. Open it and scroll."))

        self.controls["font_bold"] = b.switch(
            t("굵게", "Bold"), config.get("font_bold"), self, "toggleBold:"
        )
        self.controls["font_size"] = b.slider(
            t("가사 크기", "Lyrics"), 10, 32, config.get("font_size"),
            self, "changeFontSize:", key="font_size", unit="pt",
        )
        self.controls["sub_font_size"] = b.slider(
            t("번역·발음 크기", "Translation and pronunciation"),
            SUB_SIZE_RANGE[0], SUB_SIZE_RANGE[1],
            config.get("sub_font_size"), self, "changeSubSize:",
            key="sub_font_size", unit="pt", indent=INDENT,
        )
        # Whatever proportion the two sizes are in right now is the one that
        # gets carried when 가사 크기 moves. Seeded here so a rebuilt tab
        # picks the ratio back up from the saved sizes.
        self._sub_ratio = (
            config.get("sub_font_size") / max(config.get("font_size"), 1)
        )
        b.note(t("번역·발음 크기는 가사 크기를 따라 함께 움직입니다. 이 막대를 "
                 "직접 옮기면 그 비율로 다시 맞춰집니다.\n"
                 "지금 부르는 줄은 위아래 줄보다 자동으로 크게 나옵니다.",
                 "This size follows the lyrics size. Move this slider "
                 "yourself and the proportion between them is set from "
                 "there.\n"
                 "The line being sung is drawn larger than its neighbours "
                 "on its own."))

        b.section(t("글자 색", "Colour"))
        self.controls["adaptive_contrast"] = b.switch(
            t("뒤 화면에 따라 밝기 자동 조절", "Adapt to what is behind"),
            config.get("adaptive_contrast"), self, "toggleAdaptive:",
        )
        b.note(t("가사 뒤가 밝으면 어두운 글자로, 어두우면 밝은 글자로 "
                 "바뀝니다. 줄마다 따로 판단해서 한 줄만 흰 창에 걸쳐도 "
                 "읽힙니다.",
                 "Dark type over a bright screen and the other way round, "
                 "judged for each line on its own — so one line crossing a "
                 "white window still reads."))
        if config.get("adaptive_contrast") and not backdrop.can_capture():
            # Without the permission this cannot work at all, and the way it
            # fails is pale text on a white desktop — the app looked broken
            # rather than unpermitted.
            self.controls["grant_screen"] = b.buttons(
                t("화면 기록 권한 없음", "No screen-recording permission"),
                [(t("권한 요청하기", "Ask for it"), "requestScreen:")],
                self, indent=INDENT,
            )
            b.note(t("이 권한이 없으면 뒤 화면 밝기를 읽지 못해 밝은 배경에서 "
                     "글자가 안 보일 수 있습니다. 유리 배경을 켜는 것으로도 "
                     "가릴 수 있습니다.",
                     "Without it the brightness behind the words cannot be "
                     "read, so light desktops can swallow the type. Turning "
                     "the glass on covers for it too."), indent=INDENT)

        self.controls["text_gradient"] = b.switch(
            t("그라데이션", "Gradient"),
            config.get("text_gradient"), self, "toggleGradient:",
        )
        self.controls["gradient_source"] = b.popup(
            t("어디서 색을 가져올지", "Colours from"),
            [t(ko, en) for _, ko, en in GRADIENT_SOURCES],
            [code for code, _, _ in GRADIENT_SOURCES].index(
                config.get("gradient_source")
            ),
            self, "changeGradientSource:", indent=INDENT,
        )
        self.controls["custom_color"] = b.color(
            t("직접 고른 색", "Your colour"), config.get("custom_color"),
            self, "changeCustomColor:", indent=2 * INDENT,
            key="custom_color_label",
        )
        b.note(t("앨범 커버에서 최대 5가지 색을 뽑아 씁니다. 곡마다 달라집니다.",
                 "Up to five colours are lifted from the album art, so every "
                 "song looks different."), indent=INDENT)

        b.note(t("모양 — 여러 개를 고르면 곡마다 그중 하나를 골라 씁니다. "
                 "선형·방사형만 가만히 있고 나머지는 곡 내내 움직입니다.",
                 "Shape — tick several and each song picks one. Only the "
                 "first two hold still; the rest keep moving."),
               indent=INDENT)
        pool = set(config.get("gradient_pool"))
        for code, ko, en in GRADIENT_STYLES[1:]:
            box, label = b.style_choice(
                code, t(ko, en), code in pool, self, "toggleStylePool:",
                indent=INDENT,
            )
            self.style_boxes[code] = box
            self.style_labels[code] = label      # (label, swatch)
        self.controls["gradient_angle"] = b.slider(
            t("각도", "Angle"), 0, 360, config.get("gradient_angle"),
            self, "changeGradientAngle:", key="gradient_angle", unit="°",
            indent=INDENT,
        )

        self.controls["gradient_flow_bpm"] = b.switch(
            t("움직임을 곡 빠르기(BPM)에 맞추기", "Move in time with the song"),
            config.get("gradient_flow_bpm"), self, "toggleFlowBpm:",
            indent=INDENT,
        )
        self.controls["gradient_flow_beats"] = b.slider(
            t("몇 박자에 한 바퀴", "Beats per turn"), 1, 32,
            config.get("gradient_flow_beats"), self, "changeFlowBeats:",
            key="gradient_flow_beats", unit=t("박", ""), indent=2 * INDENT,
        )
        self.controls["gradient_flow_speed"] = b.slider(
            t("BPM을 못 찾았을 때", "When the tempo is unknown"), 2, 100,
            config.get("gradient_flow_speed"), self, "changeFlowSpeed:",
            key="gradient_flow_speed", unit="%", indent=2 * INDENT,
        )

        b.section(t("유리 배경", "Glass"))
        self.controls["glass"] = b.switch(
            t("가사 뒤에 유리 깔기", "Rest the words on glass"),
            config.get("glass"), self, "toggleGlass:",
        )
        if not GLASS_AVAILABLE:
            self.controls["glass"].setEnabled_(False)
            b.note(t("이 기능은 macOS 26 이상에서만 됩니다.",
                     "Needs macOS 26 or newer."))
        self.controls["glass_clear"] = b.switch(
            t("더 맑게", "Clearer"), config.get("glass_clear"),
            self, "toggleGlassClear:", indent=INDENT,
        )
        self.controls["glass_tint_alpha"] = b.slider(
            t("어둡게 깔기", "Darken"), 0, 60,
            round(config.get("glass_tint_alpha") * 100), self,
            "changeGlassTint:", key="glass_tint_alpha", unit="%",
            indent=INDENT,
        )
        self.controls["glass_on_light"] = b.popup(
            t("밝은 배경에서는", "Over a bright screen"),
            [t("진한 판으로 바꾸기", "Swap it for a dark panel"),
             t("그대로 유리", "Keep the glass")],
            0 if config.get("glass_on_light") != "glass" else 1,
            self, "changeGlassOnLight:", indent=INDENT,
        )
        b.note(t("줄마다 유리 알약이 하나씩 붙어 가사와 함께 움직입니다.\n"
                 "흰 화면 위의 맑은 유리는 유리로 보이지 않고, 그 위에서 "
                 "읽히려면 글자가 어두워져야 해서 앨범 색이 죽습니다. 판을 "
                 "깔면 글자가 밤에 쓰던 밝기와 채도를 그대로 씁니다. "
                 "유리의 결을 끝까지 지키고 싶다면 '그대로 유리' 를 고르세요.",
                 "Each line gets its own pane, and it travels with the line.\n"
                 "Clear glass over a white screen is barely glass, and the "
                 "words have to go dark to survive it — which is where the "
                 "album's colours die. A panel lets them keep the brightness "
                 "and saturation they have at night. Choose to keep the "
                 "glass if the material matters more than the colour."))

        b.section(t("움직임", "Motion"))
        self.controls["animate"] = b.switch(
            t("부드럽게 움직이기", "Animate"),
            config.get("animate"), self, "toggleAnimate:",
        )
        self.controls["motion_preset"] = b.popup(
            t("움직이는 방식", "Style"), [], 0, self,
            "changeMotionPreset:", indent=INDENT,
        )
        self._reload_motion_presets()
        self.motion_demo = b.motion_demo()
        b.note(t("고른 방식 그대로 위에서 계속 움직입니다. 아홉 가지가 "
                 "빠르기와 튐 정도로 갈립니다.",
                 "The sample above really moves the way you picked. The nine "
                 "differ in speed and in how far they overshoot."))

        b.disclosure(t("직접 다듬기", "Tune it yourself"),
                     self.advanced_open, self, "toggleAdvanced:")
        if not self.advanced_open:
            return

        self.controls["motion_response"] = b.slider(
            t("지속", "Duration"), 15, 100,
            round(config.get("motion_response") * 100), self,
            "changeResponse:", key="motion_response", indent=INDENT,
        )
        self.controls["motion_damping"] = b.slider(
            t("탄성", "Springiness"), 50, 100,
            round(config.get("motion_damping") * 100), self,
            "changeDamping:", key="motion_damping", indent=INDENT,
        )
        b.note(t("지속을 올리면 천천히 움직이고, 탄성을 100으로 두면 목표를 "
                 "넘어가지 않습니다. 건드리면 '직접 설정'으로 바뀝니다.",
                 "Raise the duration to slow it down; at 100 springiness it "
                 "never passes its mark. Touching either switches to Custom."),
               indent=INDENT)
        self.controls["motion_save"] = b.buttons(
            t("지금 이 움직임을", "This motion"),
            [(t("이름 붙여 저장", "Save with a name"), "saveMotion:"),
             (t("선택한 것 삭제", "Delete the selected"), "deleteMotion:")],
            self, indent=INDENT,
        )
        b.note(t("저장하면 위 목록에 추가됩니다.",
                 "Saved motions join the list above."), indent=INDENT)

    # -------------------------------------------------------------- actions

    def show_(self, sender):
        NSApp.activateIgnoringOtherApps_(True)
        self.window.makeKeyAndOrderFront_(None)

    def toggleEnabled_(self, sender):
        config.set("enabled", bool(sender.state()))

    def toggleLaunch_(self, sender):
        want = bool(sender.state())
        ok = launcher.set_launch_at_login(want)
        config.set("launch_at_login", want and ok)
        if not ok:
            sender.setState_(0)

    def toggleDock_(self, sender):
        config.set("show_dock_icon", bool(sender.state()))

    def changeSyncOffset_(self, sender):
        value = int(sender.doubleValue())
        config.set_sync_offset_for(sources.now_playing(),
                                   round(value / 1000.0, 3))
        self._show("sync_offset", value)
        self._sync_target()

    def forgetOffsets_(self, sender):
        config.set("sync_offsets", {})
        self._rebuild_tabs()

    def changePlayer_(self, sender):
        config.set("player",
                   ["auto", "spotify", "music"][sender.indexOfSelectedItem()])

    def changeScreen_(self, sender):
        index = sender.indexOfSelectedItem()
        screens = getattr(self, "_screens", [])
        config.set("screen", "" if index == 0 else screens[index - 1])

    def changeOverflow_(self, sender):
        config.set("lyric_overflow", OVERFLOW_MODES[sender.indexOfSelectedItem()][0])
        self._sync_enabled_states()
        self._repaint_previews()

    def changeMaxLines_(self, sender):
        self._store_int("lyric_max_lines", sender)
        self._repaint_previews()

    def toggleCredits_(self, sender):
        config.set("show_credits", bool(sender.state()))

    def toggleTranslate_(self, sender):
        config.set("translate_enabled", bool(sender.state()))
        self._sync_enabled_states()

    def changeTranslateModel_(self, sender):
        index = sender.indexOfSelectedItem()
        models = getattr(self, "_local_models", [])
        config.set("translate_model", "" if index == 0 else models[index - 1])

    def changeTargetLang_(self, sender):
        config.set("target_lang", LANGUAGES[sender.indexOfSelectedItem()][0])

    def toggleSkipLang_(self, sender):
        config.set(
            "skip_langs",
            [code for code, box in self.lang_boxes.items() if box.state()],
        )
        self._rebuild_tabs()

    def addKnownLang_(self, sender):
        code = match_language(sender.stringValue())
        if code is None or code in config.get("skip_langs"):
            return
        config.set("skip_langs", list(config.get("skip_langs")) + [code])
        self._rebuild_tabs()

    def toggleRomanize_(self, sender):
        config.set("romanize_enabled", bool(sender.state()))
        self._sync_enabled_states()

    def toggleRomCurrentOnly_(self, sender):
        config.set("romanize_current_only", bool(sender.state()))

    def changeFontFamily_(self, sender):
        index = sender.indexOfSelectedItem()
        config.set("font_family", "" if index == 0 else self._families[index])

    def toggleBold_(self, sender):
        config.set("font_bold", bool(sender.state()))

    def changeFontSize_(self, sender):
        self._store_int("font_size", sender)
        self._follow_font_size(int(sender.doubleValue()))

    def changeSubSize_(self, sender):
        self._store_int("sub_font_size", sender)
        # Moving this slider by hand is what sets the proportion from here on.
        self._sub_ratio = (
            int(sender.doubleValue()) / max(config.get("font_size"), 1)
        )

    @objc.python_method
    def _follow_font_size(self, size):
        """Carry 번역·발음 크기 along when 가사 크기 moves.

        The two are one decision, not two: a translation sized for 15pt
        lyrics is a footnote under 32pt ones, and everybody who dragged the
        big slider had to go find the small one afterwards. Only the
        proportion is kept — whatever the user last set by hand — so the
        small size follows without ever overruling the choice.

        The ratio is held as a float rather than recomputed from the two
        rounded sizes on every step. Recomputing lets the rounding
        accumulate, and a slider dragged across its range arrives a point or
        two below where it started.
        """
        ratio = getattr(self, "_sub_ratio", None)
        if ratio is None:
            return
        lo, hi = SUB_SIZE_RANGE
        value = min(max(int(round(size * ratio)), lo), hi)
        if value == config.get("sub_font_size"):
            return
        config.set("sub_font_size", value)
        self._show("sub_font_size", value)
        control = self.controls.get("sub_font_size")
        if control is not None:
            control.setDoubleValue_(value)

    def changeUILanguage_(self, sender):
        config.set("ui_language",
                   ["", "ko", "en"][sender.indexOfSelectedItem()])
        # Every label in the window is now the wrong language.
        self._rebuild_tabs()

    def toggleAutoUpdate_(self, sender):
        config.set("auto_update", bool(sender.state()))

    def resetSettings_(self, sender):
        """Put everything back. Thirty-odd switches deserve one way out."""
        alert = NSAlert.alloc().init()
        alert.setMessageText_(t("모든 설정을 기본값으로 되돌릴까요?",
                                "Reset every setting?"))
        alert.setInformativeText_(t(
            "글꼴·색·움직임·언어를 포함해 바꾼 것이 모두 처음 상태로 "
            "돌아갑니다. 되돌릴 수 없습니다.",
            "Type, colour, motion and languages all go back to the way they "
            "shipped. This cannot be undone."))
        alert.addButtonWithTitle_(t("되돌리기", "Reset"))
        alert.addButtonWithTitle_(t("취소", "Cancel"))
        if alert.runModal() != NSAlertFirstButtonReturn:
            return
        config.reset()
        self._rebuild_tabs()

    def replayTutorial_(self, sender):
        # The controller owns the tutorial window and the live overlay it
        # drives as a demo, so the request goes to whoever is handling
        # openTutorial: rather than to a window we do not have.
        NSApp.sendAction_to_from_("openTutorial:", None, self)

    def changeCorner_(self, sender):
        config.set("corner", CORNERS[sender.indexOfSelectedItem()][0])

    def changeMarginTop_(self, sender):
        self._store_int("margin_top", sender)

    def changeMarginRight_(self, sender):
        self._store_int("margin_right", sender)

    def toggleGlass_(self, sender):
        config.set("glass", bool(sender.state()))
        self._sync_enabled_states()

    def toggleGlassClear_(self, sender):
        config.set("glass_clear", bool(sender.state()))

    def changeGlassTint_(self, sender):
        self._store_percent("glass_tint_alpha", sender)

    def changeGlassOnLight_(self, sender):
        config.set("glass_on_light",
                   "plate" if sender.indexOfSelectedItem() == 0 else "glass")

    def toggleAdvanced_(self, sender):
        self.advanced_open = not self.advanced_open
        self._rebuild_tabs()

    def toggleAdaptive_(self, sender):
        config.set("adaptive_contrast", bool(sender.state()))
        self._rebuild_tabs()

    def requestScreen_(self, sender):
        """Raise the system's own prompt, then say what happened.

        macOS only shows this prompt once per app; after that the answer has
        to be changed in System Settings, so both routes are offered.
        """
        backdrop.request_capture()
        if backdrop.can_capture():
            self._rebuild_tabs()
            return
        alert = NSAlert.alloc().init()
        alert.setMessageText_(t("시스템 설정에서 켜주세요",
                                "Turn it on in System Settings"))
        alert.setInformativeText_(t(
            "개인정보 보호 및 보안 → 화면 기록 에서 이 앱을 켜신 뒤 "
            "앱을 다시 열어주세요.",
            "Privacy & Security → Screen Recording, switch this app on, "
            "then reopen it."))
        alert.addButtonWithTitle_(t("설정 열기", "Open Settings"))
        alert.addButtonWithTitle_(t("나중에", "Later"))
        if alert.runModal() == NSAlertFirstButtonReturn:
            NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(
                "x-apple.systempreferences:com.apple.preference.security"
                "?Privacy_ScreenCapture"
            ))

    def toggleGradient_(self, sender):
        config.set("text_gradient", bool(sender.state()))
        self._sync_enabled_states()

    def changeGradientSource_(self, sender):
        config.set(
            "gradient_source", GRADIENT_SOURCES[sender.indexOfSelectedItem()][0]
        )
        self._sync_enabled_states()

    def changeCustomColor_(self, sender):
        color = sender.color().colorUsingColorSpaceName_("NSCalibratedRGBColorSpace")
        if color is None:
            return
        config.set("custom_color", "#{:02x}{:02x}{:02x}".format(
            int(round(color.redComponent() * 255)),
            int(round(color.greenComponent() * 255)),
            int(round(color.blueComponent() * 255)),
        ))

    def toggleStylePool_(self, sender):
        """The list of shapes is the setting — there is no separate mode.

        Asking "which shape?" in a popup and "which shapes may be picked?"
        in checkboxes was the same question twice, and the checkboxes went
        grey exactly when they were most worth looking at.
        """
        chosen = [code for code, box in self.style_boxes.items() if box.state()]
        if not chosen:
            # Something has to paint the words.
            chosen = ["linear"]
            self.style_boxes["linear"].setState_(1)
        config.set("gradient_pool", chosen)
        config.set("gradient_style", "random" if len(chosen) > 1 else chosen[0])
        self._sync_enabled_states()

    def changeGradientAngle_(self, sender):
        self._store_int("gradient_angle", sender)

    def toggleFlowBpm_(self, sender):
        config.set("gradient_flow_bpm", bool(sender.state()))
        self._sync_enabled_states()

    def changeFlowBeats_(self, sender):
        self._store_int("gradient_flow_beats", sender)

    def changeFlowSpeed_(self, sender):
        self._store_int("gradient_flow_speed", sender)

    def toggleAnimate_(self, sender):
        config.set("animate", bool(sender.state()))
        self._sync_enabled_states()

    def changeMotionPreset_(self, sender):
        preset = self._motion_presets[sender.indexOfSelectedItem()]
        config.set("motion_preset", preset)

        shape = MOTION_SHAPES.get(preset)
        for saved in config.get("saved_motions"):
            if SAVED_PREFIX + saved["name"] == preset:
                shape = (saved["response"], saved["damping"])
        if shape:
            config.set("motion_response", shape[0])
            config.set("motion_damping", shape[1])
            if "motion_response" in self.controls:
                self.controls["motion_response"].setDoubleValue_(shape[0] * 100)
                self.controls["motion_damping"].setDoubleValue_(shape[1] * 100)
                self._show("motion_response", shape[0] * 100)
                self._show("motion_damping", shape[1] * 100)
        self._sync_enabled_states()
        self._step_motion_demos()

    def changeResponse_(self, sender):
        self._store_percent("motion_response", sender)
        self._claim_custom()

    def changeDamping_(self, sender):
        self._store_percent("motion_damping", sender)
        self._claim_custom()

    def saveMotion_(self, sender):
        name = _ask_for_name(self._suggested_name())
        if not name:
            return
        saved = [s for s in config.get("saved_motions") if s["name"] != name]
        saved.append({
            "name": name,
            "response": config.get("motion_response"),
            "damping": config.get("motion_damping"),
        })
        config.set("saved_motions", saved)
        self._reload_motion_presets(select=SAVED_PREFIX + name)
        config.set("motion_preset", SAVED_PREFIX + name)

    def deleteMotion_(self, sender):
        preset = config.get("motion_preset")
        if not preset.startswith(SAVED_PREFIX):
            return
        name = preset[len(SAVED_PREFIX):]
        config.set(
            "saved_motions",
            [s for s in config.get("saved_motions") if s["name"] != name],
        )
        config.set("motion_preset", "custom")
        self._reload_motion_presets(select="custom")

    def advancePreview_(self, timer):
        """Let the moving styles actually move in the samples.

        Every swatch on the 모양 tab animates, ticked or not — that is how
        somebody decides whether to tick it — so this runs while that tab is
        open rather than only when a moving style is already chosen.
        """
        if not (self.window.isVisible() and config.get("text_gradient")):
            return
        tabs = self.window.contentView()
        on_look = tabs.indexOfTabViewItem_(tabs.selectedTabViewItem()) == LOOK_TAB
        if not on_look and not any(code in palette.ANIMATED_STYLES
                                   for code in config.get("gradient_pool")):
            return
        self.preview_phase = (self.preview_phase + 1 / 60.0) % 1.0
        self._repaint_previews()

    @objc.python_method
    def _sync_target(self):
        note = getattr(self, "sync_note", None)
        if note is not None:
            note.setStringValue_(_sync_target_text())

    def stepMotionDemo_(self, timer):
        if not self.window.isVisible():
            return
        # Cheap, and it keeps the sync row honest as songs change under it.
        self._sync_target()
        tabs = self.window.contentView()
        # By index, not by label: the labels are translated now, and a
        # string comparison against one language quietly stops the sample
        # animating for everybody else.
        if tabs.indexOfTabViewItem_(tabs.selectedTabViewItem()) != LOOK_TAB:
            return
        for demo in self.motion_demos:
            demo.step()

    @objc.python_method
    def _step_motion_demos(self):
        """Answer a preset change with movement, not a still frame."""
        for demo in self.motion_demos:
            demo.step()

    @objc.python_method
    def _repaint_previews(self):
        for block in self.demos:
            block.refresh(self.preview_phase)
        for code, (label, swatch) in self.style_labels.items():
            label.configure(style_title(
                style_label(code), code, self.preview_phase
            ))
            swatch.setImage_(gradient_swatch(code, self.preview_phase))
        self._sync_reading_demo()

    @objc.python_method
    def _on_config_change(self, key):
        """Keep the samples honest as the settings move."""
        if key is None or key in PREVIEW_KEYS:
            self._repaint_previews()
        if key in (None, "enabled") and "enabled" in self.controls:
            # Toggled from the menu bar, this switch used to keep showing
            # the old answer until the window was rebuilt.
            self.controls["enabled"].setState_(
                1 if config.get("enabled") else 0
            )

    # -------------------------------------------------------------- helpers

    @objc.python_method
    def _store_int(self, key, sender):
        value = int(sender.doubleValue())
        config.set(key, value)
        self._show(key, value)

    @objc.python_method
    def _store_percent(self, key, sender):
        value = sender.doubleValue()
        config.set(key, round(value / 100.0, 2))
        self._show(key, value)

    @objc.python_method
    def _show(self, key, value):
        entry = self.value_labels.get(key)
        if entry is None:
            return
        label, unit = entry
        label.setStringValue_(f"{int(round(value))}{unit}")

    @objc.python_method
    def _claim_custom(self):
        """Moving a curve slider means the user has left the preset behind."""
        if config.get("motion_preset") == "custom":
            return
        config.set("motion_preset", "custom")
        self.controls["motion_preset"].selectItemAtIndex_(
            self._motion_presets.index("custom")
        )

    @objc.python_method
    def _suggested_name(self):
        used = {s["name"] for s in config.get("saved_motions")}
        stem = t("내 설정", "My motion")
        for n in range(1, 100):
            candidate = f"{stem} {n}"
            if candidate not in used:
                return candidate
        return stem

    @objc.python_method
    def _reload_motion_presets(self, select=None):
        entries = [(code, motion_name(e)) for e in MOTION_PRESETS
                   for code in (e[0],)] + [
            (SAVED_PREFIX + saved["name"], saved["name"])
            for saved in config.get("saved_motions")
        ]
        self._motion_presets = [code for code, _ in entries]

        popup = self.controls["motion_preset"]
        popup.removeAllItems()
        popup.addItemsWithTitles_([name for _, name in entries])

        wanted = select or config.get("motion_preset")
        if wanted not in self._motion_presets:
            wanted = "custom"
            config.set("motion_preset", wanted)
        popup.selectItemAtIndex_(self._motion_presets.index(wanted))

    @objc.python_method
    def _sync_reading_demo(self):
        """Show the real translation and romanisation, not a paraphrase."""
        block = getattr(self, "reading_demo", None)
        if block is None:
            return
        rom, trans = _reading_sample()
        # The sub-lines follow 번역·발음 크기 against 가사 크기, the way the
        # overlay does, so dragging either slider moves this sample too.
        ratio = config.get("sub_font_size") / max(config.get("font_size"), 1)
        sub_size = max(9, round(20 * ratio))
        lines = [(READING_SAMPLE, 20, 1.0)]
        if config.get("romanize_enabled"):
            lines.append((rom, sub_size, 0.7))
        if config.get("translate_enabled"):
            lines.append((trans, sub_size, 0.7))
        if lines != block.lines:
            block.set_lines(lines)

    @objc.python_method
    def _sync_enabled_states(self):
        self.controls["romanize_current_only"].setEnabled_(
            config.get("romanize_enabled")
        )
        self.controls["target_lang"].setEnabled_(config.get("translate_enabled"))
        self.controls["translate_model"].setEnabled_(config.get("translate_enabled"))


        glass = config.get("glass") and GLASS_AVAILABLE
        self.controls["glass"].setEnabled_(GLASS_AVAILABLE)
        self.controls["glass_clear"].setEnabled_(glass)
        self.controls["glass_tint_alpha"].setEnabled_(glass)
        self.controls["glass_on_light"].setEnabled_(glass)

        # "몇 줄까지" only means anything while long lines are being wrapped.
        # Left live in the other two modes it was a slider that moved and
        # changed nothing on screen.
        self.controls["lyric_max_lines"].setEnabled_(
            _overflow_mode() == "wrap"
        )

        gradient_on = config.get("text_gradient")
        pool = config.get("gradient_pool")
        self.controls["gradient_source"].setEnabled_(gradient_on)
        custom = gradient_on and config.get("gradient_source") == "custom"
        self.controls["custom_color"].setEnabled_(custom)
        # A disabled colour well is still a 490pt slab and reads as an empty
        # field somebody forgot to fill in. It only belongs on screen when
        # there is a colour to pick.
        self.controls["custom_color"].setHidden_(not custom)
        label = self.value_labels.get("custom_color_label")
        if label is not None:
            label[0].setHidden_(not custom)
        for code, box in self.style_boxes.items():
            box.setEnabled_(gradient_on)
            for view in self.style_labels[code]:
                view.setAlphaValue_(1.0 if gradient_on else 0.35)
        # The ones that spread from a centre have no direction to set.
        self.controls["gradient_angle"].setEnabled_(
            gradient_on and any(code in ANGLED_STYLES for code in pool)
        )

        flowing = gradient_on and any(
            code in palette.ANIMATED_STYLES for code in pool
        )
        self.controls["gradient_flow_bpm"].setEnabled_(flowing)
        self.controls["gradient_flow_beats"].setEnabled_(
            flowing and config.get("gradient_flow_bpm")
        )
        self.controls["gradient_flow_speed"].setEnabled_(flowing)

        animating = config.get("animate")
        for key in ("motion_preset", "motion_response", "motion_damping"):
            # The last two are gone whenever 직접 다듬기 is folded shut.
            if key in self.controls:
                self.controls[key].setEnabled_(animating)


class _Builder:
    """Lays controls out top-down, then flips into a bottom-up doc view.

    `width` is the page; `inner` is the room inside a card, which is what
    every row actually gets. Two widgets used to build themselves against
    the page and then be handed a card-sized frame — 28pt narrower — so
    their contents hung over the card's right edge, in full view, on two
    different tabs.
    """

    def __init__(self, width):
        self.width = width
        self.inner = width - 2 * PAD - 2 * CARD_PAD
        self.rows = []
        self.sections = [(None, self.rows)]
        self.value_labels = {}
        self.demos = []
        self.motion_demos = []

    def _add(self, height, view, extra=None, value=None, indent=0,
             beside=False):
        self.rows.append((height, view, extra, value, indent, beside))
        return view

    def section(self, title):
        """Start a new group. Everything after this lands on its own card."""
        self.rows = []
        self.sections.append((title, self.rows))

    def note(self, text, indent=0):
        """A line of explanation, sized to the room it actually gets.

        Counting the newlines was close enough while notes spanned the whole
        window; inside a card, indented, they have far less width and the
        last line was running off the edge.
        """
        font = NSFont.systemFontOfSize_(11)
        label = NSTextField.labelWithString_(text)
        label.setFont_(font)
        label.setTextColor_(NSColor.secondaryLabelColor())
        label.cell().setWraps_(True)

        room = self.width - 2 * PAD - 2 * CARD_PAD - indent
        measured = NSAttributedString.alloc().initWithString_attributes_(
            text, {NSFontAttributeName: font}
        ).boundingRectWithSize_options_(
            NSMakeSize(room, 10000), NSStringDrawingUsesLineFragmentOrigin
        )
        self._add(math.ceil(measured.size.height) + 12, label, indent=indent)

    def live_note(self, text):
        """A note whose words change while the window is open."""
        label = NSTextField.labelWithString_(text)
        label.setFont_(NSFont.systemFontOfSize_(11))
        label.setTextColor_(NSColor.secondaryLabelColor())
        label.cell().setWraps_(False)
        label.cell().setLineBreakMode_(NSLineBreakByTruncatingTail)
        self._add(22, label, indent=INDENT)
        return label

    def switch(self, title, value, target, action, indent=0):
        label = NSTextField.labelWithString_(title)
        control = NSSwitch.alloc().init()
        control.setState_(1 if value else 0)
        control.setTarget_(target)
        control.setAction_(action)
        # `beside` puts it next to the words rather than out on the control
        # column, which for a 50pt switch meant a hand's width of nothing.
        self._add(ROW_H, label, control, indent=indent, beside=True)
        return control

    def checkbox(self, title, value, target, action, indent=0):
        control = NSButton.alloc().init()
        control.setButtonType_(NSButtonTypeSwitch)
        control.setTitle_(title)
        control.setState_(1 if value else 0)
        control.setTarget_(target)
        control.setAction_(action)
        self._add(24, control, indent=indent)
        return control

    def style_choice(self, code, name, value, target, action, indent=0):
        """One gradient shape, written in the colours it would produce."""
        width = self.inner - indent
        row = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, 24))
        box = NSButton.alloc().initWithFrame_(NSMakeRect(0, 1, 20, 22))
        box.setButtonType_(NSButtonTypeSwitch)
        box.setTitle_("")
        box.setState_(1 if value else 0)
        box.setTarget_(target)
        box.setAction_(action)
        # The name written in its own gradient was the whole idea, and at
        # 13pt it could not carry it: ten rows came out as ten near-identical
        # pink lines, and no two shapes were tellable apart. A strip of the
        # real thing, wide enough for the shape to happen in, is what makes
        # the choice a choice.
        swatch = NSImageView.alloc().initWithFrame_(
            NSMakeRect(width - SWATCH_W - 2, 5, SWATCH_W, SWATCH_H)
        )
        swatch.setImage_(gradient_swatch(code))
        label = _GradientLabel.alloc().initWithFrame_(
            NSMakeRect(22, 0, width - 22 - SWATCH_W - 10, 24)
        )
        label.configure(style_title(name, code), box)
        row.addSubview_(box)
        row.addSubview_(label)
        row.addSubview_(swatch)
        self._add(26, row, indent=indent)
        return box, (label, swatch)

    def popup(self, title, options, index, target, action, indent=0):
        label = NSTextField.labelWithString_(title)
        control = NSPopUpButton.alloc().init()
        control.addItemsWithTitles_(options)
        if 0 <= index < len(options):
            control.selectItemAtIndex_(index)
        control.setTarget_(target)
        control.setAction_(action)
        self._add(ROW_H, label, control, indent=indent)
        return control

    def slider(self, title, lo, hi, value, target, action, key=None, unit="",
               indent=0):
        label = NSTextField.labelWithString_(title)
        control = NSSlider.alloc().init()
        control.setMinValue_(lo)
        control.setMaxValue_(hi)
        control.setDoubleValue_(value)
        control.setTarget_(target)
        control.setAction_(action)
        control.setContinuous_(True)

        readout = NSTextField.labelWithString_(f"{int(round(value))}{unit}")
        readout.setAlignment_(NSTextAlignmentRight)
        readout.setTextColor_(NSColor.secondaryLabelColor())
        readout.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(11, 0))
        if key:
            self.value_labels[key] = (readout, unit)

        self._add(ROW_H, label, control, readout, indent=indent)
        return control

    def demo(self, lines, row_h=DEMO_ROW_H, follow_overflow=False,
             credit=False, group=False):
        """A block of sample lyrics drawn the way the overlay would draw them.

        Reading a description of "줄바꿈" tells you less than seeing the
        line actually wrap, so every choice that changes how lyrics look
        gets one of these underneath it.
        """
        fields = []
        # A group is one lyric with its sub-lines: one row, one pill, the
        # way the overlay draws it.
        for _ in range(1 if group else max(len(lines), 1)):
            field = _DemoRow.alloc().initWithFrame_(NSMakeRect(0, 0, 10, 10))
            fields.append(field)
            self._add(row_h, field)
        block = _DemoBlock(fields, lines, follow_overflow, credit, group)
        self.demos.append(block)
        return block

    def motion_demo(self):
        """A stack of lyrics that really scrolls, on the real animation.

        The four presets differ in ways no sentence captures — 'slides to a
        stop' and 'overshoots slightly' read the same on paper — so the tab
        shows the movement instead of naming it.
        """
        demo = _MotionDemo(self.inner, MOTION_DEMO_H)
        self._add(MOTION_DEMO_H, demo.view)
        self.motion_demos.append(demo)
        return demo

    def disclosure(self, title, is_open, target, action):
        """A group you can fold away — for the dials most people never turn."""
        button = NSButton.alloc().init()
        button.setBordered_(False)
        button.setTitle_(("▾  " if is_open else "▸  ") + title)
        button.setFont_(NSFont.boldSystemFontOfSize_(13))
        button.setAlignment_(NSTextAlignmentLeft)
        button.setTarget_(target)
        button.setAction_(action)
        self._add(34, button)
        return button

    def combo(self, title, options, target, action):
        label = NSTextField.labelWithString_(title)
        control = NSComboBox.alloc().init()
        control.addItemsWithObjectValues_(options)
        control.setCompletes_(True)
        control.setTarget_(target)
        control.setAction_(action)
        self._add(ROW_H, label, control)
        return control

    def color(self, title, hex_value, target, action, indent=0, key=None):
        label = NSTextField.labelWithString_(title)
        if key:
            self.value_labels[key] = (label, "")
        control = NSColorWell.alloc().init()
        control.setColor_(
            NSColor.colorWithCalibratedRed_green_blue_alpha_(
                *palette.parse_hex(hex_value), 1.0
            )
        )
        control.setTarget_(target)
        control.setAction_(action)
        self._add(ROW_H, label, control, indent=indent)
        return control

    def buttons(self, title, specs, target, indent=0):
        label = NSTextField.labelWithString_(title)
        width = self.inner - LABEL_W
        row = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, ROW_H - 8))

        each = (width - 8 * (len(specs) - 1)) / len(specs)
        for i, (caption, action) in enumerate(specs):
            button = NSButton.alloc().initWithFrame_(
                NSMakeRect(i * (each + 8), 0, each, ROW_H - 8)
            )
            button.setTitle_(caption)
            button.setBezelStyle_(1)
            button.setTarget_(target)
            button.setAction_(action)
            row.addSubview_(button)

        self._add(ROW_H, label, row, indent=indent)
        return row

    def finish(self):
        groups = [(t, rows) for t, rows in self.sections if rows]
        card_w = self.width - 2 * PAD

        total = PAD
        for title, rows in groups:
            if title:
                total += HEADER_H
            total += sum(r[0] for r in rows) + 2 * CARD_PAD + CARD_GAP
        doc = _DocView.alloc().initWithFrame_(
            NSMakeRect(0, 0, self.width, total + PAD)
        )

        y = PAD
        for title, rows in groups:
            if title:
                label = NSTextField.labelWithString_(title)
                label.setFont_(NSFont.systemFontOfSize_weight_(12, 0.3))
                label.setTextColor_(NSColor.secondaryLabelColor())
                label.setFrame_(NSMakeRect(PAD + 4, y, card_w - 8, 18))
                doc.addSubview_(label)
                y += HEADER_H

            card_h = sum(r[0] for r in rows) + 2 * CARD_PAD
            card = _Card.alloc().initWithFrame_(
                NSMakeRect(PAD, y, card_w, card_h)
            )
            doc.addSubview_(card)
            self._fill_card(card, rows, card_w)
            y += card_h + CARD_GAP

        return doc

    def _fill_card(self, card, rows, card_w):
        inner = card_w - 2 * CARD_PAD
        y = CARD_PAD
        for height, view, extra, value, indent, beside in rows:
            if extra is None:
                view.setFrame_(NSMakeRect(
                    CARD_PAD + indent, y, inner - indent, height - 6
                ))
                card.addSubview_(view)
                y += height
                continue

            if beside:
                # The label takes exactly the room its words need and the
                # control follows it. Nothing here belongs on the column:
                # a switch is read together with its own label, not against
                # the sliders three rows down.
                text_w = math.ceil(view.attributedStringValue().size().width) + 2
                text_w = min(text_w, inner - indent - 60)
                view.setFrame_(
                    NSMakeRect(CARD_PAD + indent, y + 4, text_w, height - 8)
                )
                card.addSubview_(view)
                extra.setFrame_(NSMakeRect(
                    CARD_PAD + indent + text_w + SWITCH_GAP, y + 4,
                    52, height - 8,
                ))
                card.addSubview_(extra)
                y += height
                continue

            # Only the label moves in; the controls stay in one column so the
            # eye still has a straight edge to run down.
            view.setFrame_(
                NSMakeRect(CARD_PAD + indent, y + 4, LABEL_W - indent, height - 8)
            )
            card.addSubview_(view)

            ctrl_x = CARD_PAD + LABEL_W
            ctrl_w = (card_w - ctrl_x - CARD_PAD
                      - (VALUE_W if value is not None else 0))
            extra.setFrame_(NSMakeRect(ctrl_x, y + 4, ctrl_w, height - 8))
            card.addSubview_(extra)

            if value is not None:
                value.setFrame_(
                    NSMakeRect(ctrl_x + ctrl_w, y + 6, VALUE_W - 6, height - 12)
                )
                card.addSubview_(value)
            y += height


# A calm three-tone ramp. Primary red/green/blue reads as a test pattern
# rather than as something you would want your lyrics painted in.
PREVIEW_STOPS = [(0.98, 0.62, 0.42), (0.94, 0.44, 0.55), (0.55, 0.45, 0.88)]
SWATCH_W, SWATCH_H = 46, 13


def gradient_swatch(style, phase=0.0, width=None, height=None):
    """A strip drawn exactly the way that style paints lyrics.

    Sized by the caller: the settings rows have room for a small chip, the
    tour has room for a proper band, and a shape like 오로라 or 물결 needs
    the width to be recognisable at all.
    """
    width = int(width or SWATCH_W)
    height = int(height or SWATCH_H)
    image = NSImage.alloc().initWithSize_(NSMakeSize(width, height))
    image.lockFocus()
    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
        NSMakeRect(0, 0, width, height), height / 2, height / 2
    ).addClip()
    if style == "solid":
        palette.solid_color(PREVIEW_STOPS[0]).setFill()
    else:
        palette.gradient_color(
            width, height, PREVIEW_STOPS, style=style, phase=phase
        ).setFill()
    NSBezierPath.fillRect_(NSMakeRect(0, 0, width, height))
    image.unlockFocus()
    return image


def style_title(name, style, phase=0.0):
    """A gradient style's name, written in that very gradient.

    The name doubles as the sample: it is painted in the style it names,
    so no extra "this is what it looks like" line is needed.
    """
    if config.get("text_gradient"):
        color = palette.gradient_color(
            300, 18, PREVIEW_STOPS,
            angle=float(config.get("gradient_angle")), style=style, phase=phase,
        )
    else:
        color = NSColor.labelColor()
    return NSAttributedString.alloc().initWithString_attributes_(
        name,
        {NSFontAttributeName: NSFont.systemFontOfSize_(13),
         NSForegroundColorAttributeName: color},
    )


def preview_text(sample, size=None, centered=False, phase=0.0,
                 align=None, truncate=False, solid=False, sub=False):
    """The sample lyric, rendered with the settings as they stand."""
    size = size or config.get("font_size")
    family = config.get("font_family")
    bold = config.get("font_bold")

    # A sub-line is never set in the bold weight, the same way the overlay
    # sets it.
    if sub:
        bold = False

    font = None
    if family:
        font = NSFont.fontWithName_size_(f"{family}-{'Bold' if bold else 'Regular'}", size)
        if font is None:
            font = NSFont.fontWithName_size_(family, size)
    if font is None:
        font = NSFont.systemFontOfSize_weight_(size, 0.23 if bold else 0.0)

    if sub:
        color = palette.sub_color(PREVIEW_STOPS, True,
                                  glass=bool(config.get("glass")))
    elif solid:
        # Credits are printed flat, the way the overlay prints them.
        color = palette.solid_color(PREVIEW_STOPS[0])
    elif config.get("text_gradient"):
        style = config.get("gradient_style")
        if style == "random":
            style = "flow"
        color = palette.gradient_color(
            WIDTH - 2 * PAD - 40, size + 8, PREVIEW_STOPS,
            angle=float(config.get("gradient_angle")), style=style, phase=phase,
        )
    else:
        color = NSColor.labelColor()

    attrs = {NSFontAttributeName: font, NSForegroundColorAttributeName: color}
    if centered:
        align = NSTextAlignmentCenter
    if align is not None or truncate:
        # An attributed string carries its own alignment; without this it
        # falls back to natural and drifts away from the rest of the panel.
        paragraph = NSMutableParagraphStyle.alloc().init()
        if align is not None:
            paragraph.setAlignment_(align)
        if truncate:
            paragraph.setLineBreakMode_(NSLineBreakByTruncatingTail)
        attrs[NSParagraphStyleAttributeName] = paragraph
    return NSAttributedString.alloc().initWithString_attributes_(sample, attrs)


class _DemoRow(NSView):
    """One sample line, drawn where and how the overlay would draw it.

    The pill is not decoration sitting next to the words — it is the glass
    the words are printed on, so both are measured from the same rectangle
    and pinned to whichever corner the overlay is set to.
    """

    @objc.python_method
    def configure(self, attributed, mode="none"):
        self.configure_group([attributed] if attributed is not None else [],
                             mode)

    @objc.python_method
    def configure_group(self, lines, mode="none"):
        """One lyric and the sub-lines that share its pill.

        The overlay measures a line together with its pronunciation and its
        translation and puts one pane behind the three of them. This drew a
        pane per line, so the sample promised a shape the app never makes —
        on the one panel whose whole job is "this is what you will get".
        """
        self._lines = [a for a in lines if a is not None and a.length()]
        self._mode = mode
        self.setNeedsDisplay_(True)

    @objc.python_method
    def text_room(self):
        """Width the words themselves may use, once the pill is paid for."""
        return self.bounds().size.width - 2 * (DEMO_EDGE + DEMO_PILL_PAD_X)

    def drawRect_(self, rect):
        lines = getattr(self, "_lines", None)
        if not lines:
            self._place_pill(None)
            return

        # Same reason the overlay's labels do it: a pattern colour tiles
        # from the drawing context's origin, and without pinning it the
        # sample's ramp starts wherever this row happens to sit in the
        # window — so the preview showed a gradient the overlay never draws.
        self.setWantsLayer_(True)
        NSGraphicsContext.currentContext().setPatternPhase_(NSMakePoint(0, 0))

        bounds = self.bounds()
        room = self.text_room()
        wrap = getattr(self, "_mode", "none") == "wrap"

        measured = []
        for attributed in lines:
            if wrap:
                box = attributed.boundingRectWithSize_options_(
                    NSMakeSize(room, 1000),
                    NSStringDrawingUsesLineFragmentOrigin,
                )
                measured.append(
                    (attributed, min(box.size.width, room), box.size.height)
                )
            else:
                # A single line ignores the width it is given, so ask for the
                # natural size and clamp — that is what gets truncated.
                size = attributed.size()
                measured.append(
                    (attributed, min(size.width, room), size.height)
                )

        widest = max(w for _, w, _ in measured)
        total = (sum(h for _, _, h in measured)
                 + DEMO_LINE_GAP * (len(measured) - 1))
        top = (bounds.size.height + total) / 2

        if config.get("glass") and GLASS_AVAILABLE:
            right = (bounds.size.width - DEMO_EDGE - DEMO_PILL_PAD_X
                     if _demo_aligns_right() else None)
            left = (right - widest if right is not None
                    else DEMO_EDGE + DEMO_PILL_PAD_X)
            self._place_pill(NSMakeRect(
                left - DEMO_PILL_PAD_X, top - total - DEMO_PILL_PAD_Y,
                widest + 2 * DEMO_PILL_PAD_X, total + 2 * DEMO_PILL_PAD_Y,
            ))
        else:
            self._place_pill(None)

        y = top
        for attributed, width, height in measured:
            y -= height
            if _demo_aligns_right():
                x = bounds.size.width - DEMO_EDGE - DEMO_PILL_PAD_X - width
            else:
                x = DEMO_EDGE + DEMO_PILL_PAD_X
            attributed.drawInRect_(NSMakeRect(x, y, width, height))
            y -= DEMO_LINE_GAP

    @objc.python_method
    def _place_pill(self, rect):
        """Draw the sample's pill as a real layer, not a bezier path.

        `NSBezierPath` rounds corners with an arc, and an arc is the one
        thing Apple's corner is not — a preview drawn that way disagrees
        with the overlay it is meant to be showing. A layer-backed view
        takes the same continuous curve the real pill's mask uses, so both
        are drawn by the system rather than by two different guesses.
        """
        view = getattr(self, "_pill_view", None)
        if rect is None:
            if view is not None:
                view.setHidden_(True)
            return
        if view is None:
            view = NSView.alloc().initWithFrame_(rect)
            view.setWantsLayer_(True)
            view.layer().setCornerCurve_(GLASS_CORNER_CURVE)
            view.layer().setBackgroundColor_(
                NSColor.colorWithCalibratedWhite_alpha_(0.62, 0.16).CGColor()
            )
            # Behind the words, which this view draws itself.
            self.addSubview_positioned_relativeTo_(view, -1, None)
            self._pill_view = view
        view.setHidden_(False)
        view.setFrame_(rect)
        view.layer().setCornerRadius_(
            min(GLASS_CORNER, rect.size.height * GLASS_CORNER_MAX_SHARE)
        )


class _Card(NSView):
    """One group of settings on its own raised panel.

    Bold text alone was carrying the grouping, and against a flat window
    that is nothing for the eye to catch: every control looked equally
    important and equally unrelated. A panel per group is what the system's
    own settings do, and it is the whole difference between scanning and
    reading.
    """

    def isFlipped(self):
        return True

    def drawRect_(self, rect):
        bounds = self.bounds()
        path = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            NSMakeRect(0, 0, bounds.size.width, bounds.size.height),
            CARD_RADIUS, CARD_RADIUS,
        )
        if _window_is_dark(self):
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.055).setFill()
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.075).setStroke()
        else:
            NSColor.colorWithCalibratedWhite_alpha_(1.0, 0.80).setFill()
            NSColor.colorWithCalibratedWhite_alpha_(0.0, 0.09).setStroke()
        path.fill()
        path.setLineWidth_(1.0)
        path.stroke()


def _window_is_dark(view):
    name = view.effectiveAppearance().bestMatchFromAppearancesWithNames_(
        [NSAppearanceNameAqua, NSAppearanceNameDarkAqua]
    )
    return name == NSAppearanceNameDarkAqua


class _DocView(NSView):
    """A page that grows downward.

    An unflipped document view puts its origin at the bottom, so a page
    shorter than the window sinks and a fresh scroll view opens at the end
    of the page. Padding the page to the window's height only papered over
    it — and broke again the moment the real clip view turned out to be 14pt
    taller than the guess. Flipping the view fixes both for good.
    """

    def isFlipped(self):
        return True


class _GradientLabel(NSView):
    """A line of gradient text next to a checkbox.

    An NSButton refuses to paint its title in a pattern colour — the title
    comes out blank — so the words are drawn here instead, and a click
    anywhere on them still lands on the box.
    """

    @objc.python_method
    def configure(self, attributed, button=None):
        self._attributed = attributed
        if button is not None:
            self._button = button
        self.setNeedsDisplay_(True)

    def drawRect_(self, rect):
        attributed = getattr(self, "_attributed", None)
        if attributed is None or not attributed.length():
            return
        bounds = self.bounds()
        size = attributed.size()
        attributed.drawInRect_(NSMakeRect(
            0, (bounds.size.height - size.height) / 2,
            bounds.size.width, size.height,
        ))

    def mouseDown_(self, event):
        button = getattr(self, "_button", None)
        if button is not None and button.isEnabled():
            button.performClick_(None)


class _MotionDemo:
    """Three rows stepped on a timer, animated by the overlay's own code."""

    def __init__(self, width, height):
        self.index = 0
        # The page itself is flipped so it grows downward, and a layer inside
        # a flipped view is translated downward too — the stack would slide
        # the wrong way. An unflipped container of its own puts the animation
        # back in the coordinates the overlay's curves were written for.
        self.view = NSView.alloc().initWithFrame_(
            NSMakeRect(0, 0, width, height)
        )
        self.view.setWantsLayer_(True)
        self.stack = NSView.alloc().initWithFrame_(
            NSMakeRect(0, 0, width, height)
        )
        self.stack.setWantsLayer_(True)
        self.view.addSubview_(self.stack)
        self.rows = []
        top = height - MOTION_STEP - MOTION_TOP_PAD
        for i in range(3):
            row = NSView.alloc().initWithFrame_(
                NSMakeRect(0, top - i * MOTION_STEP, width, MOTION_STEP)
            )
            row.setWantsLayer_(True)
            field = NSTextField.labelWithString_("")
            field.setFrame_(NSMakeRect(0, 0, width, MOTION_STEP))
            field.cell().setLineBreakMode_(NSLineBreakByTruncatingTail)
            row.addSubview_(field)
            self.stack.addSubview_(row)
            self.rows.append((row, field))
        self.fill()

    def fill(self):
        align = NSTextAlignmentRight if _demo_aligns_right() else NSTextAlignmentLeft
        for i, (row, field) in enumerate(self.rows):
            line = MOTION_SAMPLE[(self.index + i) % len(MOTION_SAMPLE)]
            field.setAttributedStringValue_(preview_text(
                line, MOTION_BASE_SIZE * MOTION_ROW_SCALE[i], align=align
            ))
            row.setAlphaValue_(MOTION_ROW_ALPHA[i])

    def step(self):
        self.index += 1
        self.fill()
        if not config.get("animate"):
            return
        # The same three moves the overlay makes: the stack slides up, each
        # row inherits the look of the row that was below it, and the line
        # coming into focus grows into place.
        self.stack.layer().addAnimation_forKey_(
            overlay_mod.scroll_animation(MOTION_STEP), "scroll"
        )
        for i, (row, _) in enumerate(self.rows):
            layer = row.layer()
            was = MOTION_ROW_ALPHA[i + 1] if i + 1 < len(MOTION_ROW_ALPHA) else 0.0
            if was != MOTION_ROW_ALPHA[i]:
                fade = CABasicAnimation.animationWithKeyPath_("opacity")
                fade.setFromValue_(was)
                fade.setToValue_(MOTION_ROW_ALPHA[i])
                fade.setDuration_(overlay_mod.motion_duration())
                layer.addAnimation_forKey_(fade, "fade")

            ratio = (MOTION_ROW_SCALE[i + 1] / MOTION_ROW_SCALE[i]
                     if i + 1 < len(MOTION_ROW_SCALE) else 1.0)
            if abs(ratio - 1.0) > 0.001:
                anchor = row.frame().size.width if _demo_aligns_right() else 0.0
                grow = overlay_mod.motion("transform")
                grow.setFromValue_(NSValue.valueWithCATransform3D_(
                    overlay_mod._scale_about_right(ratio, anchor, 0.0)
                ))
                grow.setToValue_(
                    NSValue.valueWithCATransform3D_(CATransform3DIdentity)
                )
                layer.addAnimation_forKey_(grow, "resize")


class _DemoBlock:
    """Sample lines that redraw themselves whenever a setting moves."""

    def __init__(self, fields, lines, follow_overflow=False, credit=False,
                 group=False):
        self.fields = fields
        self.lines = list(lines)
        self.follow_overflow = follow_overflow
        self.credit = credit
        self.group = group

    def set_lines(self, lines):
        self.lines = list(lines)
        self.refresh()

    def refresh(self, phase=0.0):
        mode = _overflow_mode() if self.follow_overflow else "none"
        if self.credit:
            # Credits ignore the overflow setting and always wrap, so the
            # sample has to as well.
            mode = "wrap"
        align = NSTextAlignmentRight if _demo_aligns_right() else NSTextAlignmentLeft

        if self.group:
            # Every line shares one pill, so they are drawn together and the
            # first one is the lyric — the rest take the quiet sub treatment.
            drawn = []
            for i, (text, size, _) in enumerate(self.lines):
                if not text:
                    continue
                drawn.append(preview_text(
                    text, size, phase=phase, align=align, sub=(i > 0)
                ))
            self.fields[0].setAlphaValue_(1.0)
            self.fields[0].configure_group(drawn, mode)
            return

        for i, field in enumerate(self.fields):
            if i >= len(self.lines):
                field.configure(None)
                continue
            text, size, dim = self.lines[i]
            if self.credit:
                size = max(round(config.get("sub_font_size") * size), 8)
            if mode == "extend":
                # The real window grows sideways to hold the line. This panel
                # cannot, so shrink the sample instead: the promise being
                # demonstrated is "nothing is cut", not a size in points.
                size = _fit_size(text, size, field.text_room())
            field.setAlphaValue_(dim)
            field.configure(
                preview_text(text, size, phase=phase, align=align,
                             truncate=(mode == "truncate"), solid=self.credit),
                mode,
            )


def _scroll_offset(scroll):
    """How far the view has travelled down from the top of its document."""
    return scroll.contentView().bounds().origin.y


def _restore_scroll(scroll, from_top):
    """Put a freshly built page back where the old one was."""
    span = max(0, scroll.documentView().frame().size.height
               - scroll.contentSize().height)
    scroll.contentView().scrollToPoint_(NSMakePoint(0, min(from_top, span)))
    scroll.reflectScrolledClipView_(scroll.contentView())


def _screen_names():
    from AppKit import NSScreen
    return [str(s.localizedName()) for s in NSScreen.screens()]


def _sync_target_text():
    """Whose timing the dial is about to move."""
    track = sources.now_playing()
    if not track:
        return t("지금 재생 중인 곡이 없어 기본값을 바꿉니다",
                 "Nothing playing — this changes the default")
    artist, title = track
    return t(f"지금 조정 중: {title} — {artist}",
             f"Adjusting: {title} — {artist}")


def _demo_aligns_right():
    return str(config.get("corner")).endswith("right")


def _fit_size(text, size, room):
    """Largest size at or below `size` that keeps `text` on one line.

    Text width is not quite linear in point size — hinting rounds each
    glyph — so one division lands a little over the line. Close in on it.
    """
    if room <= 0:
        return size
    for _ in range(5):
        width = preview_text(text, size).size().width
        if width <= room:
            return size
        size = max(9.0, size * room / width * 0.98)
    return size


READING_SAMPLE = "君の名前を呼ぶよ"
# What the sample line means, for the two languages this interface speaks.
# The panel runs the real pipeline first — that is the point of it — but the
# online translator is throttled often enough that the row selling
# translation routinely came up blank, on the one panel whose job is to show
# that translation happens at all. A written-in reading is never wrong for a
# line we chose ourselves.
READING_GLOSS = {"ko": "너의 이름을 부를거야", "en": "I'll call out your name"}
_reading_cache = {}


def reading_sample():
    """What the app really produces for the sample line, or a known gloss."""
    if not _reading_cache:
        lang = textproc.line_language(READING_SAMPLE)
        rom = textproc.romanize_lines([READING_SAMPLE], lang)
        _reading_cache["rom"] = rom[0] if rom else ""
        trans = ""
        try:
            trans = textproc.translate_lines(
                [READING_SAMPLE], config.get("target_lang")
            )[0]
        except Exception:
            trans = ""
        _reading_cache["trans"] = trans or READING_GLOSS.get(
            config.get("target_lang"), READING_GLOSS["en"]
        )
    return _reading_cache.get("rom", ""), _reading_cache.get("trans", "")


# Kept as the private spelling too: the tour imports one of these names.
_reading_sample = reading_sample


def _preview_font_menu(popup, families):
    """Draw each font's name in its own face, so the list can be browsed."""
    for i, family in enumerate(families):
        if not family:
            continue
        font = NSFont.fontWithName_size_(family, PREVIEW_SIZE)
        if font is None:
            continue
        popup.itemAtIndex_(i).setAttributedTitle_(
            NSAttributedString.alloc().initWithString_attributes_(
                family, {NSFontAttributeName: font}
            )
        )


def _ask_for_name(default):
    """Prompt for a name. Returns None if the user backs out."""
    alert = NSAlert.alloc().init()
    alert.setMessageText_(t("이름을 정해주세요", "Give it a name"))
    alert.setInformativeText_(t(
        "지금 설정한 움직임을 이 이름으로 저장합니다.",
        "The motion you have set now is saved under this name."))
    alert.addButtonWithTitle_(t("저장", "Save"))
    alert.addButtonWithTitle_(t("취소", "Cancel"))

    field = NSTextField.alloc().initWithFrame_(NSMakeRect(0, 0, 240, 24))
    field.setStringValue_(default)
    alert.setAccessoryView_(field)
    alert.window().setInitialFirstResponder_(field)

    if alert.runModal() != NSAlertFirstButtonReturn:
        return None
    return field.stringValue().strip() or None
