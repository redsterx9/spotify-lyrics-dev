"""A guided setup shown the first time the app runs.

Each page sets a real preference and shows the result, so the choices are
made by looking rather than by reading a description of them.
"""

import objc
from AppKit import (
    NSApp,
    NSBackingStoreBuffered,
    NSButton,
    NSButtonTypeRadio,
    NSButtonTypeSwitch,
    NSColor,
    NSComboBox,
    NSFont,
    NSImage,
    NSImageView,
    NSMakeRect,
    NSPopUpButton,
    NSSlider,
    NSTextAlignmentCenter,
    NSTextAlignmentLeft,
    NSTextAlignmentRight,
    NSTextField,
    NSView,
    NSWindow,
    NSWindowStyleMaskBorderless,
    NSWindowStyleMaskClosable,
    NSWindowStyleMaskTitled,
)
from Foundation import NSObject, NSTimer, NSValue
from Quartz import CABasicAnimation, CATransform3DIdentity

from ..core.i18n import t
from ..core.config import (
    COMMON_LANGUAGES,
    LANGUAGES,
    language_gloss,
    match_language as _match_language,
    config,
    native_name,
)
from .settings_window import (
    CORNERS,
    GRADIENT_STYLES,
    MOTION_PRESETS,
    motion_name,
    PREVIEW_SAMPLE,
    READING_SAMPLE,
    gradient_swatch,
    preview_text,
    reading_sample as _reading_sample,
)
from . import backdrop_impl as backdrop
from . import sources
from . import overlay as overlay_mod
from .overlay import GLASS_AVAILABLE, OVERLAY_LEVEL
from .windows import DismissableWindow
from ..core import textproc

WIDTH = 620
HEIGHT = 560
PAD = 36
BODY_TOP = HEIGHT - 190

SAMPLE_LINES = [
    "Don't go crying 울지 마요",
    "君の名前を呼ぶよ",
    "可不可以不想你",
    "You're on your own in the real world",
    "밤하늘에 별이 쏟아지고",
]

PREVIEW_SIZE = 30
# Wide enough that a drifting blob or a sweeping band is recognisable; a
# 46pt chip shows every shape as the same smear of pink.
TOUR_SWATCH_W = 116
TOUR_SWATCH_H = 16

# Lyric, pronunciation, translation — what the HUD shows during the tour.
DEMO_LINES = [
    ("君の名前を呼ぶよ", "kun no namae wo yobu yo", "너의 이름을 부를거야"),
    ("夜の街を歩いて", "yoru no machi wo aruite", "밤거리를 걸으며"),
    ("可不可以不想你", "kě bù kě yǐ bù xiǎng nǐ", "보고 싶어도 될까요?"),
    ("Don't go crying", "", "울지 마요"),
    ("静かな海の音", "shizuka na umi no oto", "조용한 바다 소리"),
]
STEP = 46
# Mirrors the overlay's own row treatment so the sample is not a stand-in.
ROW_SCALE = [0.72, 1.0, 0.72, 0.72]
ROW_ALPHA = [0.42, 1.0, 0.55, 0.0]

class TutorialWindow(NSObject):
    def init(self):
        self = objc.super(TutorialWindow, self).init()
        if self is None:
            return None
        self.page = 0
        self.lang_boxes = {}
        self.motion_rows = []
        self.motion_index = 0
        self.motion_timer = None
        self.permission_timer = None
        self.permission_rows = []
        self.color_phase = 0.0
        self.overlay = None
        self.set_demo = None
        self.demo_timer = None
        self.demo_index = 0
        self.test_backdrop = None
        self._build()
        NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
            1 / 20.0, self, "flowColor:", None, True
        )
        return self

    @objc.python_method
    def attach(self, overlay, set_demo):
        """Borrow the real HUD so the tour can show it in place."""
        self.overlay = overlay
        self.set_demo = set_demo

    # ---------------------------------------------------------------- build

    @objc.python_method
    def _build(self):
        window = DismissableWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(0, 0, WIDTH, HEIGHT),
            NSWindowStyleMaskTitled | NSWindowStyleMaskClosable,
            NSBackingStoreBuffered,
            False,
        )
        window.setTitle_(t("가사 오버레이 둘러보기", "Lyrics Overlay Tour"))
        window.setReleasedWhenClosed_(False)

        content = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, WIDTH, HEIGHT))

        self.icon = NSImageView.alloc().initWithFrame_(
            NSMakeRect(WIDTH / 2 - 22, HEIGHT - 84, 44, 44)
        )
        self.icon.setImageScaling_(3)
        content.addSubview_(self.icon)

        self.title_field = _label(
            NSMakeRect(PAD, HEIGHT - 132, WIDTH - 2 * PAD, 30),
            NSFont.boldSystemFontOfSize_(20), NSColor.labelColor(),
        )
        content.addSubview_(self.title_field)

        self.body_field = _label(
            NSMakeRect(PAD, HEIGHT - 178, WIDTH - 2 * PAD, 40),
            NSFont.systemFontOfSize_(13), NSColor.secondaryLabelColor(),
        )
        content.addSubview_(self.body_field)

        # Each page owns a view that lives in here.
        self.stage = NSView.alloc().initWithFrame_(
            NSMakeRect(PAD, 96, WIDTH - 2 * PAD, BODY_TOP - 96)
        )
        content.addSubview_(self.stage)

        self.dots = _label(
            NSMakeRect(PAD, 66, WIDTH - 2 * PAD, 20),
            NSFont.systemFontOfSize_(13), NSColor.tertiaryLabelColor(),
        )
        content.addSubview_(self.dots)

        self.back_button = _button(
            NSMakeRect(PAD, 22, 110, 32), t("이전", "Back"), self, "goBack:"
        )
        content.addSubview_(self.back_button)

        self.next_button = _button(
            NSMakeRect(WIDTH - PAD - 140, 22, 140, 32), t("다음", "Next"), self, "goNext:"
        )
        self.next_button.setKeyEquivalent_("\r")
        content.addSubview_(self.next_button)

        window.setContentView_(content)
        window.center()
        window.setDelegate_(self)
        self.window = window

        self.pages = [
            ("character.bubble",
             t("어떤 언어를 쓰시나요?", "What language do you read?"),
             t("번역은 이 언어로 나옵니다.\n"
               "이 언어로 된 노래에는 번역도 발음도 붙이지 않습니다.",
               "Lyrics get translated into this.\n"
               "Songs already in it are left alone."),
             self._stage_main_language),
            ("music.note.list",
             t("재생 중인 가사가 화면에 뜹니다", "Your lyrics, on screen"),
             t("Spotify에서 노래를 틀면 화면 구석에 가사가 나타납니다.\n"
               "클릭은 그대로 통과하니 작업에 방해되지 않습니다.",
               "Play something in Spotify and the words appear in a corner.\n"
               "Clicks pass straight through, so nothing gets in your way."),
             self._stage_intro),
            ("lock.shield",
             t("두 가지만 허락해 주세요", "Two things to allow"),
             t("가사를 띄우려면 macOS 가 두 가지를 물어봅니다.\n"
               "지금 켜두면 나중에 헤맬 일이 없습니다.",
               "macOS asks for two permissions before any of this works.\n"
               "Granting them now saves hunting for them later."),
             self._stage_permissions),
            ("globe",
             t("그 밖에 아는 언어가 있나요?", "Any other languages you read?"),
             t("여기 체크한 언어에도 번역과 발음을 붙이지 않습니다.\n"
               "이미 알아듣는 노래에 자막이 붙으면 거슬리니까요.",
               "Songs in these get no translation and no pronunciation.\n"
               "A gloss under words you already understand is just noise."),
             self._stage_language),
            ("character.book.closed",
             t("모르는 언어는 어떻게 할까요?", "And the ones you don\u0027t?"),
             t("가사 아래에 무엇을 함께 보여줄지 고르세요.",
               "Choose what goes underneath each line."),
             self._stage_reading),
            ("rectangle.inset.topright.filled",
             t("어디에, 얼마나 크게", "Where, and how big"),
             t("가사가 놓일 자리와 글자 크기를 정하세요.",
               "Pick the corner it sits in and the size of the type."),
             self._stage_place),
            ("arrow.up.and.down",
             t("가사가 넘어가는 느낌", "How lines change"),
             t("아래 예시가 실제로 그 방식대로 움직입니다. 골라보세요.",
               "The sample below really moves the way you pick."),
             self._stage_motion),
            ("paintpalette",
             t("글자 색", "The colour of the words"),
             t("앨범 커버에서 대표 색을 뽑아 칠합니다. 모양을 골라보세요.",
               "Colours come from the album art. Pick how they are laid on."),
             self._stage_color),
            ("sparkles",
             t("배경과 크레딧", "Glass and credits"),
             t("가사 뒤에 유리 배경을 깔 수 있습니다.",
               "The words can rest on a pane of glass."),
             self._stage_extras),
            ("gearshape",
             t("준비 끝", "You are set"),
             t("메뉴 막대 ♪ 아이콘에서 설정을 열 수 있습니다.\n"
               "안 보인다면 언제든 다시 바꿀 수 있습니다.",
               "The ♪ in the menu bar opens the settings.\n"
               "Nothing here is final — change any of it later."),
             self._stage_done),
        ]
        self._render()

    # --------------------------------------------------------------- stages

    @objc.python_method
    def _stage_main_language(self, view):
        width = view.frame().size.width
        top = view.frame().size.height - 24
        current = config.get("target_lang")

        self.main_lang_buttons = []
        for i, code in enumerate(COMMON_LANGUAGES):
            radio = NSButton.alloc().initWithFrame_(NSMakeRect(
                (i % 3) * (width / 3), top - (i // 3) * 32, width / 3 - 10, 24
            ))
            radio.setButtonType_(NSButtonTypeRadio)
            radio.setTitle_(native_name(code))
            radio.setState_(1 if code == current else 0)
            radio.setTarget_(self)
            radio.setAction_("chooseMainLang:")
            view.addSubview_(radio)
            self.main_lang_buttons.append((code, radio))

        rows = (len(COMMON_LANGUAGES) + 2) // 3
        combo = NSComboBox.alloc().initWithFrame_(
            NSMakeRect(0, top - rows * 32 - 30, width, 26)
        )
        combo.addItemsWithObjectValues_([native_name(c) for c, _ in LANGUAGES])
        combo.setCompletes_(True)
        combo.setPlaceholderString_(t("목록에 없다면 여기에 입력하세요",
                                     "Not listed? Type it here"))
        combo.setTarget_(self)
        combo.setAction_("setMainLangByName:")
        view.addSubview_(combo)

        self.main_lang_note = _label(
            NSMakeRect(0, top - rows * 32 - 68, width, 22),
            NSFont.systemFontOfSize_(12), NSColor.secondaryLabelColor(),
        )
        view.addSubview_(self.main_lang_note)
        self._sync_main_language()

    @objc.python_method
    def _stage_intro(self, view):
        self._make_lyric_stack(view, view.frame().size.height - 40)

    @objc.python_method
    def _stage_permissions(self, view):
        """Ask for the two permissions here, where they can still be fixed.

        The tour used to run nine pages without mentioning either of them.
        Refusing the first one leaves the app with no lyrics at all and no
        explanation; refusing the second leaves pale words on a white
        desktop. Both are worth one page.
        """
        width = view.frame().size.width
        top = view.frame().size.height - 30
        self.permission_rows = []

        for i, key in enumerate(("spotify", "screen")):
            y = top - i * 96
            title = _label(
                NSMakeRect(0, y, width - 130, 22),
                NSFont.boldSystemFontOfSize_(14), NSColor.labelColor(),
                align=NSTextAlignmentLeft,
            )
            title.setStringValue_(
                t("Spotify 제어", "Control of Spotify") if key == "spotify"
                else t("화면 기록", "Screen recording")
            )
            view.addSubview_(title)

            why = _label(
                NSMakeRect(0, y - 40, width - 130, 38),
                NSFont.systemFontOfSize_(11), NSColor.secondaryLabelColor(),
                align=NSTextAlignmentLeft,
            )
            why.setStringValue_(
                t("지금 재생 중인 곡과 재생 위치를 읽습니다.\n"
                  "없으면 가사가 아예 뜨지 않습니다.",
                  "Reads which song is playing and where it is.\n"
                  "Without it no lyrics appear at all.")
                if key == "spotify" else
                t("가사 뒤 화면의 밝기를 재서 글자색을 정합니다.\n"
                  "없으면 밝은 배경에서 글자가 안 보일 수 있습니다.",
                  "Measures the brightness behind the words to colour them.\n"
                  "Without it light desktops can swallow the type.")
            )
            view.addSubview_(why)

            state = _label(
                NSMakeRect(width - 128, y, 128, 22),
                NSFont.systemFontOfSize_(12), NSColor.secondaryLabelColor(),
                align=NSTextAlignmentRight,
            )
            view.addSubview_(state)

            button = _button(
                NSMakeRect(width - 128, y - 32, 128, 28),
                t("허용하기", "Allow"), self, "grantPermission:",
            )
            button.setIdentifier_(key)
            view.addSubview_(button)
            self.permission_rows.append((key, state, button))

        self.permission_note = _label(
            NSMakeRect(0, top - 214, width, 34),
            NSFont.systemFontOfSize_(11), NSColor.tertiaryLabelColor(),
            align=NSTextAlignmentLeft,
        )
        view.addSubview_(self.permission_note)
        self._sync_permissions()

    @objc.python_method
    def _sync_permissions(self):
        granted = {
            "spotify": sources.can_control_spotify(),
            "screen": backdrop.can_capture(),
        }
        for key, state, button in getattr(self, "permission_rows", []):
            ok = granted[key]
            state.setStringValue_(
                t("허용됨", "Allowed") if ok else t("아직", "Not yet")
            )
            state.setTextColor_(
                NSColor.systemGreenColor() if ok
                else NSColor.secondaryLabelColor()
            )
            button.setHidden_(bool(ok))
        note = getattr(self, "permission_note", None)
        if note is not None:
            note.setStringValue_(
                "" if all(granted.values()) else
                t("허용 창이 안 뜬다면 시스템 설정 → 개인정보 보호 및 보안 "
                  "에서 직접 켤 수 있습니다. 나중에 설정에서도 됩니다.",
                  "If no prompt appears, switch them on in System Settings → "
                  "Privacy & Security. Settings can take you there later too.")
            )

    def grantPermission_(self, sender):
        """Raise the real prompt, then say what came of it."""
        if sender.identifier() == "screen":
            backdrop.request_capture()
        else:
            sources.request_spotify_control()
        self._sync_permissions()

    @objc.python_method
    def _stage_language(self, view):
        self.lang_boxes = {}
        known = set(config.get("skip_langs"))
        codes = COMMON_LANGUAGES + [c for c in known if c not in COMMON_LANGUAGES]

        width = view.frame().size.width
        top = view.frame().size.height - 20
        for i, code in enumerate(codes):
            box = NSButton.alloc().initWithFrame_(NSMakeRect(
                (i % 3) * (width / 3), top - (i // 3) * 30, width / 3 - 10, 24
            ))
            box.setButtonType_(NSButtonTypeSwitch)
            box.setTitle_(native_name(code))
            box.setState_(1 if code in known else 0)
            box.setTarget_(self)
            box.setAction_("toggleLang:")
            view.addSubview_(box)
            self.lang_boxes[code] = box

        rows = (len(codes) + 2) // 3
        combo = NSComboBox.alloc().initWithFrame_(
            NSMakeRect(0, top - rows * 30 - 34, width, 26)
        )
        combo.addItemsWithObjectValues_([native_name(c) for c, _ in LANGUAGES])
        combo.setCompletes_(True)
        combo.setPlaceholderString_(t("다른 언어 찾기 — 이름을 입력하세요",
                                     "Find another language — type its name"))
        combo.setTarget_(self)
        combo.setAction_("addLang:")
        view.addSubview_(combo)

    @objc.python_method
    def _stage_reading(self, view):
        width = view.frame().size.width
        top = view.frame().size.height - 24

        self.translate_box = _check(
            NSMakeRect(0, top, width, 24),
            t("번역 보여주기", "Show a translation"),
            config.get("translate_enabled"), self, "toggleTranslate:",
        )
        view.addSubview_(self.translate_box)

        self.romanize_box = _check(
            NSMakeRect(0, top - 32, width, 24),
            t("읽는 법(발음) 보여주기", "Show how it is pronounced"),
            config.get("romanize_enabled"), self, "toggleRomanize:",
        )
        view.addSubview_(self.romanize_box)

        available = len(textproc.available_romanizers())
        note = _label(
            NSMakeRect(20, top - 62, width - 20, 20),
            NSFont.systemFontOfSize_(11), NSColor.tertiaryLabelColor(),
            align=NSTextAlignmentLeft,
        )
        note.setStringValue_(t(
            f"발음 표기는 {available}개 언어에서 됩니다 — "
            "일본어·중국어·한국어는 정밀하게, 나머지는 대략적으로.",
            f"Pronunciation works for {available} languages — carefully for "
            "Japanese, Chinese and Korean, roughly for the rest.",
        ))
        view.addSubview_(note)

        sample = _label(
            NSMakeRect(0, top - 150, width, 40),
            NSFont.systemFontOfSize_(PREVIEW_SIZE), NSColor.labelColor(),
        )
        sample.setAttributedStringValue_(
            preview_text(READING_SAMPLE, PREVIEW_SIZE, centered=True)
        )
        view.addSubview_(sample)

        self.reading_rom = _label(
            NSMakeRect(0, top - 178, width, 20),
            NSFont.systemFontOfSize_(14), NSColor.secondaryLabelColor(),
        )
        view.addSubview_(self.reading_rom)

        self.reading_trans = _label(
            NSMakeRect(0, top - 202, width, 20),
            NSFont.systemFontOfSize_(14), NSColor.secondaryLabelColor(),
        )
        view.addSubview_(self.reading_trans)
        self._sync_reading()

    @objc.python_method
    def _stage_place(self, view):
        width = view.frame().size.width
        top = view.frame().size.height - 24
        current = config.get("corner")

        self.corner_buttons = []
        for i, (code, ko, en) in enumerate(CORNERS):
            name = t(ko, en)
            radio = NSButton.alloc().initWithFrame_(NSMakeRect(
                (i % 2) * (width / 2), top - (i // 2) * 30, width / 2 - 10, 24
            ))
            radio.setButtonType_(NSButtonTypeRadio)
            radio.setTitle_(name)
            radio.setState_(1 if code == current else 0)
            radio.setTarget_(self)
            radio.setAction_("chooseCorner:")
            view.addSubview_(radio)
            self.corner_buttons.append((code, radio))

        caption = _label(
            NSMakeRect(0, top - 96, width, 20),
            NSFont.systemFontOfSize_(12), NSColor.secondaryLabelColor(),
        )
        caption.setStringValue_(t("글자 크기", "Type size"))
        view.addSubview_(caption)

        slider = NSSlider.alloc().initWithFrame_(
            NSMakeRect(width / 2 - 130, top - 124, 260, 24)
        )
        slider.setMinValue_(10)
        slider.setMaxValue_(32)
        slider.setDoubleValue_(config.get("font_size"))
        slider.setContinuous_(True)
        slider.setTarget_(self)
        slider.setAction_("changeSize:")
        view.addSubview_(slider)

        self.size_sample = _label(
            NSMakeRect(0, top - 200, width, 50),
            NSFont.systemFontOfSize_(PREVIEW_SIZE), NSColor.labelColor(),
        )
        view.addSubview_(self.size_sample)
        self._sync_size_sample()

    @objc.python_method
    def _stage_extras(self, view):
        width = view.frame().size.width
        top = view.frame().size.height - 24

        self.glass_box = _check(
            NSMakeRect(0, top, width, 24),
            t("가사 뒤에 유리 배경 깔기  ·  추천",
              "Rest the words on glass  ·  recommended"),
            config.get("glass"), self, "toggleGlass:",
        )
        if not GLASS_AVAILABLE:
            self.glass_box.setEnabled_(False)
            self.glass_box.setTitle_(t(
                "가사 뒤에 유리 배경 깔기  ·  macOS 26 이상 필요",
                "Rest the words on glass  ·  needs macOS 26"))
        view.addSubview_(self.glass_box)

        note = _label(
            NSMakeRect(20, top - 34, width - 20, 34),
            NSFont.systemFontOfSize_(11), NSColor.tertiaryLabelColor(),
            align=NSTextAlignmentLeft,
        )
        note.setStringValue_(t(
            "아래 버튼으로 화면에 진짜 배경을 깔아두고, 위 체크를 켜고 끄면서\n"
            "실제 오버레이가 어떻게 보이는지 직접 비교해 보세요.",
            "Lay a real backdrop on the screen with the buttons below, then\n"
            "switch the glass on and off and compare the actual overlay."))
        view.addSubview_(note)

        for i, (label, kind) in enumerate(
            ((t("어두운 배경 깔기", "Dark backdrop"), "dark"),
             (t("밝은 배경 깔기", "Light backdrop"), "light"),
             (t("배경 치우기", "Clear it"), "none"))
        ):
            button = _button(
                NSMakeRect(i * (width / 3), top - 84, width / 3 - 10, 30),
                label, self, "changeTestBackdrop:",
            )
            button.setIdentifier_(kind)
            view.addSubview_(button)


        self.credits_box = _check(
            NSMakeRect(0, top - 140, width, 24),
            t("곡이 끝나면 크레딧 보여주기", "Roll the credits after the song"),
            config.get("show_credits"), self, "toggleCredits:",
        )
        view.addSubview_(self.credits_box)

        note2 = _label(
            NSMakeRect(20, top - 176, width - 20, 32),
            NSFont.systemFontOfSize_(11), NSColor.tertiaryLabelColor(),
            align=NSTextAlignmentLeft,
        )
        note2.setStringValue_(t(
            "마지막 가사가 지나간 뒤 작사·작곡·편곡이 흘러갑니다.\n"
            "크레딧이 없는 곡은 곡 제목과 아티스트로 마무리합니다.",
            "Once the last line has gone by, the writing and production "
            "credits roll.\nSongs without any close on the title and artist."))
        view.addSubview_(note2)

    @objc.python_method
    def _stage_motion(self, view):
        width = view.frame().size.width

        popup = NSPopUpButton.alloc().initWithFrame_(
            NSMakeRect(0, view.frame().size.height - 26, 240, 26)
        )
        popup.addItemsWithTitles_([motion_name(e) for e in MOTION_PRESETS[:-1]])
        codes = [e[0] for e in MOTION_PRESETS[:-1]]
        current = config.get("motion_preset")
        popup.selectItemAtIndex_(codes.index(current) if current in codes else 0)
        popup.setTarget_(self)
        popup.setAction_("changeMotion:")
        view.addSubview_(popup)
        self._motion_codes = codes

        self._make_lyric_stack(view, view.frame().size.height - 70)

    @objc.python_method
    def _stage_color(self, view):
        width = view.frame().size.width
        top = view.frame().size.height - 26
        gradient_on = config.get("text_gradient")

        self.color_buttons = []
        for i, (code, name) in enumerate(
            (("solid", t("단색", "One colour")),
             ("gradient", t("그라데이션", "Gradient")))
        ):
            radio = NSButton.alloc().initWithFrame_(
                NSMakeRect(i * 180, top, 170, 24)
            )
            radio.setButtonType_(NSButtonTypeRadio)
            radio.setTitle_(name)
            radio.setState_(
                1 if (code == "gradient") == bool(gradient_on) else 0
            )
            radio.setTarget_(self)
            radio.setAction_("chooseColor:")
            view.addSubview_(radio)
            self.color_buttons.append((code, radio))

        hint = _label(
            NSMakeRect(0, top - 30, width, 20),
            NSFont.systemFontOfSize_(11), NSColor.tertiaryLabelColor(),
            align=NSTextAlignmentLeft,
        )
        hint.setStringValue_(t(
            "여러 개를 고르면 곡마다 그중에서 하나씩 골라 씁니다",
            "Tick several and each song picks one of them"))
        view.addSubview_(hint)

        # Two columns of shapes, each with a strip of the real thing beside
        # its name. The strip is the description: at sample-text size the
        # ten shapes came out as ten near-identical pink lines, so there was
        # nothing here to choose between.
        pool = set(config.get("gradient_pool"))
        self.style_boxes = []
        self.style_samples = []
        col_w = width / 2
        # Clear of the hint above it. These used to start at top - 44 while
        # the hint sat at top - 34 and was 20 tall, so the first row of
        # samples was drawn straight through the sentence.
        first_row = top - 62
        for i, entry in enumerate(GRADIENT_STYLES[1:]):
            code, name = entry[0], t(entry[1], entry[2])
            col, row = i % 2, i // 2
            x = col * col_w
            y = first_row - row * 34
            box = _check(
                NSMakeRect(x, y, 118, 22), name.split(" — ")[0],
                code in pool, self, "toggleStyle:",
            )
            view.addSubview_(box)
            self.style_boxes.append((code, box))

            sample = NSImageView.alloc().initWithFrame_(
                NSMakeRect(x + 122, y + 3, TOUR_SWATCH_W, TOUR_SWATCH_H)
            )
            sample.setImage_(gradient_swatch(
                code, width=TOUR_SWATCH_W, height=TOUR_SWATCH_H))
            view.addSubview_(sample)
            self.style_samples.append((code, sample))

        self._sync_color_sample()

    @objc.python_method
    def _stage_done(self, view):
        field = _label(
            NSMakeRect(0, view.frame().size.height - 90, view.frame().size.width, 44),
            NSFont.systemFontOfSize_(PREVIEW_SIZE), NSColor.labelColor(),
        )
        field.setAttributedStringValue_(preview_text(PREVIEW_SAMPLE, PREVIEW_SIZE, centered=True))
        view.addSubview_(field)

        note = _label(
            NSMakeRect(0, view.frame().size.height - 150, view.frame().size.width, 40),
            NSFont.systemFontOfSize_(12), NSColor.tertiaryLabelColor(),
        )
        note.setStringValue_(t(
            "여기서 정한 것은 모두 설정에서 다시 바꿀 수 있습니다.\n"
            "메뉴 막대 ♪ → 둘러보기 로 이 안내를 다시 볼 수도 있습니다.",
            "Everything chosen here can be changed again in Settings.\n"
            "Menu bar ♪ → Take the tour brings this back any time."))
        view.addSubview_(note)

    # --------------------------------------------------------------- render

    @objc.python_method
    def _render(self):
        icon, title, body, stage = self.pages[self.page]

        image = NSImage.imageWithSystemSymbolName_accessibilityDescription_(
            icon, None
        )
        if image is not None:
            image.setTemplate_(True)
        self.icon.setImage_(image)
        self.icon.setContentTintColor_(NSColor.controlAccentColor())

        self.title_field.setStringValue_(title)
        self.body_field.setStringValue_(body)
        self.dots.setStringValue_(
            "  ".join("●" if i == self.page else "○" for i in range(len(self.pages)))
        )
        self.back_button.setHidden_(self.page == 0)
        self.next_button.setTitle_(
            t("시작하기", "Start") if self.page == len(self.pages) - 1
            else t("다음", "Next")
        )

        for sub in list(self.stage.subviews()):
            sub.removeFromSuperview()
        stage(self.stage)
        self._set_motion_running(stage in (self._stage_motion, self._stage_intro))
        self._set_permission_watch(stage == self._stage_permissions)

    # -------------------------------------------------------------- actions

    def show_(self, sender):
        self.page = 0
        self._render()
        NSApp.activateIgnoringOtherApps_(True)
        self.window.center()
        self.window.makeKeyAndOrderFront_(None)
        self._set_demo_running(True)

    @objc.python_method
    def hide(self):
        """Put the tour away when the listener's attention goes elsewhere.

        Except on the permissions page: granting one sends them out to
        macOS's own prompt or to System Settings, and the page is sitting
        there watching for the answer. Closing the tour mid-errand would
        leave them nothing to come back to.
        """
        if not self.window.isVisible():
            return
        if self.pages[self.page][3] == self._stage_permissions:
            return
        self.window.performClose_(None)

    def goBack_(self, sender):
        self.page = max(0, self.page - 1)
        self._render()

    def goNext_(self, sender):
        if self.page >= len(self.pages) - 1:
            config.set("tutorial_seen", True)
            self._set_motion_running(False)
            self._set_demo_running(False)
            self._set_permission_watch(False)
            self.window.orderOut_(None)
            return
        self.page += 1
        self._render()

    def toggleLang_(self, sender):
        config.set(
            "skip_langs",
            [code for code, box in self.lang_boxes.items() if box.state()],
        )

    def addLang_(self, sender):
        typed = sender.stringValue().strip()
        code = _match_language(typed)
        if code is None or code in config.get("skip_langs"):
            return
        config.set("skip_langs", list(config.get("skip_langs")) + [code])
        self._render()

    def chooseMainLang_(self, sender):
        code = next(
            (c for c, button in self.main_lang_buttons if button is sender), None
        )
        if code:
            self._apply_main_language(code)

    def setMainLangByName_(self, sender):
        typed = sender.stringValue().strip()
        code = _match_language(typed)
        if code:
            self._apply_main_language(code)
            self._render()

    def toggleTranslate_(self, sender):
        config.set("translate_enabled", bool(sender.state()))
        self._sync_reading()

    def toggleRomanize_(self, sender):
        config.set("romanize_enabled", bool(sender.state()))
        self._sync_reading()

    def changeMotion_(self, sender):
        config.set("motion_preset", self._motion_codes[sender.indexOfSelectedItem()])

    def chooseColor_(self, sender):
        code = next(
            (c for c, button in self.color_buttons if button is sender), None
        )
        if code is None:
            return
        config.set("text_gradient", code == "gradient")
        self._sync_color_sample()

    def toggleStyle_(self, sender):
        chosen = [code for code, box in self.style_boxes if box.state()]
        if not chosen:  # never leave the pool empty
            chosen = ["linear"]
            self.style_boxes[0][1].setState_(1)
        config.set("gradient_pool", chosen)
        # One shape means that shape; several means pick per song.
        config.set(
            "gradient_style", "random" if len(chosen) > 1 else chosen[0]
        )
        self._sync_color_sample()

    def chooseCorner_(self, sender):
        code = next(
            (c for c, button in self.corner_buttons if button is sender), None
        )
        if code:
            config.set("corner", code)

    def changeSize_(self, sender):
        config.set("font_size", int(sender.doubleValue()))
        self._sync_size_sample()

    def toggleGlass_(self, sender):
        config.set("glass", bool(sender.state()))

    def changeTestBackdrop_(self, sender):
        """Lay a real sheet of colour behind the HUD so glass can be judged."""
        self._show_test_backdrop(sender.identifier())

    def toggleCredits_(self, sender):
        config.set("show_credits", bool(sender.state()))

    def flowColor_(self, timer):
        if self.page >= len(self.pages) or self.pages[self.page][3] != self._stage_color:
            return
        if not (self.window.isVisible() and config.get("text_gradient")):
            return
        self.color_phase = (self.color_phase + 1 / 60.0) % 1.0
        self._sync_color_sample()

    def stepMotion_(self, timer):
        self.motion_index += 1
        self._fill_motion_rows()
        if not config.get("animate"):
            return

        # Same three moves the overlay makes: the stack slides, each row
        # takes on the look of the row below it, and the incoming line grows.
        self.motion_stack.layer().addAnimation_forKey_(
            overlay_mod.scroll_animation(STEP), "scroll"
        )
        for i, (row, _) in enumerate(self.motion_rows):
            layer = row.layer()
            from_alpha = ROW_ALPHA[i + 1] if i + 1 < len(ROW_ALPHA) else 0.0
            if from_alpha != ROW_ALPHA[i]:
                fade = CABasicAnimation.animationWithKeyPath_("opacity")
                fade.setFromValue_(from_alpha)
                fade.setToValue_(ROW_ALPHA[i])
                fade.setDuration_(overlay_mod.motion_duration())
                layer.addAnimation_forKey_(fade, "fade")

            ratio = (ROW_SCALE[i + 1] / ROW_SCALE[i]) if i + 1 < len(ROW_SCALE) else 1.0
            if abs(ratio - 1.0) > 0.001:
                grow = overlay_mod.motion("transform")
                grow.setFromValue_(NSValue.valueWithCATransform3D_(
                    overlay_mod._scale_about_right(ratio, 0.0, 0.0)
                ))
                grow.setToValue_(
                    NSValue.valueWithCATransform3D_(CATransform3DIdentity)
                )
                layer.addAnimation_forKey_(grow, "resize")

    # -------------------------------------------------------------- helpers

    @objc.python_method
    def _make_lyric_stack(self, view, top):
        """Three rows that really scroll, driven by the overlay's own code."""
        width = view.frame().size.width
        stack = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, width, top))
        stack.setWantsLayer_(True)
        view.addSubview_(stack)

        self.motion_rows = []
        base = top - 50
        for i in range(3):
            row = NSView.alloc().initWithFrame_(
                NSMakeRect(0, base - i * STEP, width, 40)
            )
            row.setWantsLayer_(True)
            row.setAlphaValue_(ROW_ALPHA[i])
            field = _label(
                NSMakeRect(0, 0, width, 40),
                NSFont.systemFontOfSize_(PREVIEW_SIZE), NSColor.labelColor(),
            )
            row.addSubview_(field)
            stack.addSubview_(row)
            self.motion_rows.append((row, field))

        self.motion_stack = stack
        self._fill_motion_rows()

    @objc.python_method
    def _fill_motion_rows(self):
        for i, (row, field) in enumerate(self.motion_rows):
            line = SAMPLE_LINES[(self.motion_index + i) % len(SAMPLE_LINES)]
            field.setAttributedStringValue_(
                preview_text(line, PREVIEW_SIZE * ROW_SCALE[i], centered=True)
            )
            row.setAlphaValue_(ROW_ALPHA[i])

    def windowWillClose_(self, notification):
        self._set_demo_running(False)
        self._set_motion_running(False)
        self._set_permission_watch(False)

    def demoStep_(self, timer):
        """Push sample lyrics through the real overlay, on the real screen."""
        if self.overlay is None:
            return
        kinds = []
        if config.get("romanize_enabled"):
            kinds.append("rom")
        if config.get("translate_enabled"):
            kinds.append("trans")
        self.overlay.set_sub_kinds(kinds)

        rows = []
        for slot in range(5):
            i = self.demo_index - 2 + slot
            line = DEMO_LINES[i % len(DEMO_LINES)] if i >= 0 else ("", "", "")
            rows.append({"lyric": line[0], "rom": line[1], "trans": line[2]})
        self.overlay.show_rows(self.demo_index, rows)
        self.overlay.show()
        self.demo_index += 1

    @objc.python_method
    def _show_test_backdrop(self, kind):
        if self.test_backdrop is not None:
            self.test_backdrop.orderOut_(None)
            self.test_backdrop = None
        if kind == "none" or self.overlay is None:
            return

        frame = self.overlay.window.frame()
        window = NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            NSMakeRect(frame.origin.x - 60, frame.origin.y - 60,
                       frame.size.width + 120, frame.size.height + 120),
            NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False,
        )
        window.setBackgroundColor_(
            NSColor.colorWithCalibratedWhite_alpha_(
                0.10 if kind == "dark" else 0.99, 1.0
            )
        )
        # Just under the overlay, so the HUD still floats above it.
        window.setLevel_(OVERLAY_LEVEL - 1)
        window.setIgnoresMouseEvents_(True)
        window.orderFrontRegardless()
        self.test_backdrop = window

    @objc.python_method
    def _set_demo_running(self, running):
        if self.set_demo is None:
            return
        if running and self.demo_timer is None:
            self.set_demo(True)
            self.demo_index = 0
            self.demoStep_(None)
            self.demo_timer = (
                NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                    2.4, self, "demoStep:", None, True
                )
            )
        elif not running and self.demo_timer is not None:
            self.demo_timer.invalidate()
            self.demo_timer = None
            self._show_test_backdrop("none")
            self.set_demo(False)

    @objc.python_method
    def _set_permission_watch(self, running):
        """Re-read the two permissions while that page is up.

        macOS grants them outside this app — in its own prompt, or in System
        Settings — so nothing tells us when the answer changes. Looking
        again once a second is what lets the page turn green by itself.
        """
        if running and self.permission_timer is None:
            self.permission_timer = (
                NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                    1.0, self, "pollPermissions:", None, True
                )
            )
        elif not running and self.permission_timer is not None:
            self.permission_timer.invalidate()
            self.permission_timer = None

    def pollPermissions_(self, timer):
        self._sync_permissions()

    @objc.python_method
    def _set_motion_running(self, running):
        if running and self.motion_timer is None:
            self.motion_timer = (
                NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
                    1.9, self, "stepMotion:", None, True
                )
            )
        elif not running and self.motion_timer is not None:
            self.motion_timer.invalidate()
            self.motion_timer = None

    @objc.python_method
    def _apply_main_language(self, code):
        """The reading language: translate into it, never out of it."""
        config.set("target_lang", code)
        known = list(config.get("skip_langs"))
        if code not in known:
            config.set("skip_langs", known + [code])
        for other, button in getattr(self, "main_lang_buttons", []):
            button.setState_(1 if other == code else 0)
        self._sync_main_language()

    @objc.python_method
    def _sync_main_language(self):
        name = language_gloss(config.get("target_lang"))
        self.main_lang_note.setStringValue_(
            t(f"번역은 {name}로 나옵니다.", f"Lyrics will be translated into {name}.")
        )

    @objc.python_method
    def _sync_reading(self):
        # Run the real pipeline rather than quoting it, so the example can
        # never drift from what the overlay actually produces.
        rom, trans = _reading_sample()
        self.reading_rom.setStringValue_(
            rom if config.get("romanize_enabled") else ""
        )
        self.reading_trans.setStringValue_(
            trans if config.get("translate_enabled") else ""
        )

    @objc.python_method
    def _sync_size_sample(self):
        self.size_sample.setAttributedStringValue_(
            preview_text(PREVIEW_SAMPLE, config.get("font_size") * 1.6,
                         centered=True)
        )

    @objc.python_method
    def _sync_color_sample(self):
        gradient_on = config.get("text_gradient")
        for code, view in getattr(self, "style_samples", []):
            view.setImage_(gradient_swatch(
                code if gradient_on else "solid", self.color_phase,
                width=TOUR_SWATCH_W, height=TOUR_SWATCH_H,
            ))
            view.setAlphaValue_(1.0 if gradient_on else 0.4)
        for _, box in getattr(self, "style_boxes", []):
            box.setEnabled_(gradient_on)


def _label(frame, font, color, align=NSTextAlignmentCenter):
    """A line of tour text.

    Centring is right for the samples, which stand on their own, and wrong
    for the sentence under a checkbox: that one belongs to the control, and
    floating it in the middle of the page cut the tie between them.
    """
    field = NSTextField.labelWithString_("")
    field.setFrame_(frame)
    field.setFont_(font)
    field.setTextColor_(color)
    field.setAlignment_(align)
    field.cell().setWraps_(True)
    return field


def _check(frame, title, value, target, action):
    box = NSButton.alloc().initWithFrame_(frame)
    box.setButtonType_(NSButtonTypeSwitch)
    box.setTitle_(title)
    box.setState_(1 if value else 0)
    box.setTarget_(target)
    box.setAction_(action)
    return box


def _button(frame, title, target, action):
    button = NSButton.alloc().initWithFrame_(frame)
    button.setTitle_(title)
    button.setBezelStyle_(1)
    button.setTarget_(target)
    button.setAction_(action)
    return button
