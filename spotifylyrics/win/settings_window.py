"""Preferences window for the lyrics overlay, on Windows.

Grouped into tabs with plain-language labels, since this ships to people
who did not write it and should not have to guess what a control does.

Built the same way the Mac window is: a small builder collects rows, and
each tab is a list of calls that say what it contains rather than where it
goes. That is not imitation for its own sake — it is what lets the two
windows stay the same window. The labels, the explanations and the sample
lyrics all come from `core.ui_spec`, so a sentence rewritten once is
rewritten on both.

Where the two genuinely differ, they differ on purpose:

  tabs        a QTabWidget across the top, which is what a Windows
              multi-page dialog looks like. The Mac puts its pages in the
              toolbar because that is what Mac settings windows do now.
  shortcuts   Ctrl rather than Command, and Esc closes the window — both
              are what a Windows user's hands already expect.
  permissions the Mac has a button that asks for Screen Recording. Windows
              needs no such permission, so that row is absent rather than
              present and inert.
"""

import math

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QFont, QKeySequence, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSlider,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core import geometry, textproc, updates
from ..core.config import (
    COMMON_LANGUAGES,
    LANGUAGES,
    config,
    match_language,
    native_name,
)
from ..core.i18n import t
from ..core import player as player_mod
from ..core.motion import SAVED_PREFIX
from ..core.ui_spec import (
    ANGLED_STYLES,
    CORNERS,
    CREDIT_LINES,
    CREDIT_ROW_H,
    DEMO_GROUP_ROW_H,
    DEMO_LINES,
    DEMO_ROW_H,
    DEMO_WRAP_ROW_H,
    GRADIENT_SOURCES,
    GRADIENT_STYLES,
    LONG_LINE,
    MOTION_PRESETS,
    ONLINE_ENGINE,
    OVERFLOW_MODES,
    READING_SAMPLE,
    SUB_SIZE_RANGE,
    app_version,
    motion_name,
    style_label,
)
from . import launcher_impl as launcher
from . import icon as icon_mod
from . import previews
from .widgets import Card, ColorWell, ToggleSwitch

WIDTH = 620
HEIGHT = 660
PAD = 18
CARD_PAD = 12
LABEL_W = 215
INDENT = 20
PREVIEW_SAMPLE = "Don't go crying 울지 마요"
PREVIEW_TEXT_SIZE = 26

# What each preset looks like on the two curve sliders, so switching presets
# leaves them somewhere sensible to keep adjusting from.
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

# Which settings change what a preview draws, so a change repaints them
# rather than leaving a picture of the old setting on screen.
PREVIEW_KEYS = {
    "font_family", "font_size", "font_bold", "text_gradient",
    "gradient_style", "gradient_angle", "gradient_source", "custom_color",
    "glass", "corner", "lyric_overflow", "lyric_max_lines",
    "translate_enabled", "romanize_enabled", "target_lang",
    "sub_font_size", "glass_clear", "glass_tint_alpha",
}


class _Builder:
    """Collects the rows of one tab, then lays them out into cards.

    `width` is the page; `inner` is the room inside a card, which is what
    every row actually gets. A widget built against the page and then given
    a card-sized frame hangs over the card's edge, in full view — which is
    exactly the bug the Mac builder carries a comment about.
    """

    def __init__(self, width):
        self.width = width
        self.inner = width - 2 * PAD - 2 * CARD_PAD
        self.groups = [(None, [])]
        self.value_labels = {}
        self.demos = []
        self.motion_demos = []

    # --------------------------------------------------------------- rows

    def _row(self, widget):
        self.groups[-1][1].append(widget)
        return widget

    def _pair(self, title, control, indent=0, value=None, beside=False):
        """A label with a control, either on the column or beside the words.

        `beside` puts the control next to its own label rather than out on
        the control column. A 40pt switch sent to the column leaves a hand's
        width of nothing between the words and the thing they name, and the
        eye has to cross it on every row. Sliders and popups do line up,
        because that is what a straight edge is for.
        """
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(indent, 0, 0, 0)
        layout.setSpacing(10)

        label = QLabel(title)
        label.setWordWrap(False)
        if beside:
            layout.addWidget(label, 0)
            layout.addWidget(control, 0)
            layout.addStretch(1)
        else:
            label.setFixedWidth(LABEL_W - indent)
            layout.addWidget(label, 0)
            layout.addWidget(control, 1)
            if value is not None:
                value.setFixedWidth(52)
                value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                layout.addWidget(value, 0)
        return self._row(row)

    def section(self, title):
        """Start a new group. Everything after this lands on its own card."""
        self.groups.append((title, []))

    def note(self, text, indent=0):
        """A line of explanation, wrapped to the room it actually gets."""
        label = QLabel(text)
        label.setWordWrap(True)
        label.setContentsMargins(indent, 2, 0, 6)
        font = label.font()
        font.setPointSizeF(max(font.pointSizeF() - 1.0, 7.0))
        label.setFont(font)
        label.setEnabled(False)          # the system's own "secondary" tone
        return self._row(label)

    def live_note(self, text):
        label = QLabel(text)
        label.setContentsMargins(INDENT, 0, 0, 4)
        font = label.font()
        font.setPointSizeF(max(font.pointSizeF() - 1.0, 7.0))
        label.setFont(font)
        label.setEnabled(False)
        return self._row(label)

    def switch(self, title, value, handler, indent=0):
        control = ToggleSwitch()
        control.setChecked(bool(value))
        control.toggled.connect(handler)
        self._pair(title, control, indent=indent, beside=True)
        return control

    def checkbox(self, title, value, handler, indent=0):
        control = QCheckBox(title)
        control.setChecked(bool(value))
        control.toggled.connect(handler)
        control.setContentsMargins(indent, 0, 0, 0)
        self._row(control)
        return control

    def style_choice(self, code, name, value, handler, indent=0):
        """One gradient shape, shown as a strip of the real thing.

        The name written in its own gradient was the original idea and it
        could not carry it: at label size, ten rows came out as ten
        near-identical pink lines and no two shapes were tellable apart. A
        strip wide enough for the shape to happen in is what makes the
        choice a choice.
        """
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(indent, 0, 0, 0)
        layout.setSpacing(8)
        box = QCheckBox(name)
        box.setChecked(bool(value))
        box.toggled.connect(handler)
        swatch = QLabel()
        swatch.setFixedSize(previews.SWATCH_W, previews.SWATCH_H)
        layout.addWidget(box, 1)
        layout.addWidget(swatch, 0)
        self._row(row)
        return box, swatch

    def popup(self, title, options, index, handler, indent=0):
        control = QComboBox()
        control.addItems(options)
        if 0 <= index < len(options):
            control.setCurrentIndex(index)
        control.currentIndexChanged.connect(handler)
        self._pair(title, control, indent=indent)
        return control

    def slider(self, title, lo, hi, value, handler, key=None, unit="",
               indent=0):
        control = QSlider(Qt.Horizontal)
        control.setMinimum(int(lo))
        control.setMaximum(int(hi))
        control.setValue(int(round(value)))
        control.valueChanged.connect(handler)

        readout = QLabel(f"{int(round(value))}{unit}")
        readout.setEnabled(False)
        font = QFont(readout.font())
        font.setStyleHint(QFont.Monospace)
        readout.setFont(font)
        if key:
            self.value_labels[key] = (readout, unit)
        self._pair(title, control, indent=indent, value=readout)
        return control

    def demo(self, lines, row_h=DEMO_ROW_H, follow_overflow=False,
             credit=False, group=False):
        """Sample lyrics drawn the way the overlay would draw them."""
        widget = previews.DemoRow(lines, row_h, follow_overflow, credit, group)
        self.demos.append(widget)
        return self._row(widget)

    def motion_demo(self):
        widget = previews.MotionDemo()
        self.motion_demos.append(widget)
        return self._row(widget)

    def disclosure(self, title, is_open, handler):
        """A group you can fold away — for the dials most people never turn."""
        button = QPushButton(("▾  " if is_open else "▸  ") + title)
        button.setFlat(True)
        button.setStyleSheet("text-align: left; border: none; padding: 4px;")
        font = button.font()
        font.setBold(True)
        button.setFont(font)
        button.clicked.connect(handler)
        return self._row(button)

    def combo(self, title, options, handler):
        control = QComboBox()
        control.setEditable(True)
        control.addItems(options)
        control.setCurrentIndex(-1)
        control.setInsertPolicy(QComboBox.NoInsert)
        control.lineEdit().returnPressed.connect(handler)
        control.activated.connect(lambda _index: handler())
        self._pair(title, control)
        return control

    def color(self, title, hex_value, handler, indent=0, key=None):
        control = ColorWell(hex_value)
        control.colorPicked.connect(handler)
        row = self._pair(title, control, indent=indent, beside=True)
        if key:
            self.value_labels[key] = (row.findChild(QLabel), "")
        return control

    def buttons(self, title, specs, indent=0):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        made = []
        for caption, handler in specs:
            button = QPushButton(caption)
            button.clicked.connect(handler)
            layout.addWidget(button)
            made.append(button)
        layout.addStretch(1)
        self._pair(title, row, indent=indent)
        return made

    # -------------------------------------------------------------- finish

    def finish(self):
        """Lay the collected rows out as titled cards on a scrolling page."""
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(PAD, PAD, PAD, PAD)
        column.setSpacing(14)

        for title, rows in self.groups:
            if not rows:
                continue
            if title:
                header = QLabel(title)
                font = header.font()
                font.setBold(True)
                font.setPointSizeF(max(font.pointSizeF() - 0.5, 7.0))
                header.setFont(font)
                header.setEnabled(False)
                header.setContentsMargins(4, 0, 0, 0)
                column.addWidget(header)

            card = Card()
            inner = QVBoxLayout(card)
            inner.setContentsMargins(CARD_PAD, CARD_PAD, CARD_PAD, CARD_PAD)
            inner.setSpacing(6)
            for row in rows:
                inner.addWidget(row)
            column.addWidget(card)

        column.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidget(page)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        # Wheel and Page Up/Down work without this; what it adds is that the
        # page itself takes focus, so somebody arriving by Tab can scroll.
        scroll.setFocusPolicy(Qt.StrongFocus)
        return scroll


class SettingsWindow(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.controls = {}
        self.value_labels = {}
        self.lang_boxes = {}
        self.style_boxes = {}
        self.style_swatches = {}
        self.demos = []
        self.motion_demos = []
        self.preview_phase = 0.0
        self.advanced_open = False
        self._families = []
        self._screens = []
        self._local_models = []
        self._sub_ratio = (config.get("sub_font_size")
                           / max(config.get("font_size"), 1))

        self.setWindowTitle(t("가사 오버레이 설정", "Lyrics Overlay Settings"))
        self.setWindowIcon(icon_mod.app_icon())
        # A resizable window with a sensible minimum, because Windows users
        # expect to be able to drag a dialog bigger and because the cards
        # reflow when they do. The Mac window is fixed; this is one of the
        # places where following the platform beats following the Mac.
        self.resize(WIDTH, HEIGHT)
        self.setMinimumSize(520, 420)
        self.setSizeGripEnabled(True)
        self.setWindowFlag(Qt.WindowMinimizeButtonHint, True)
        self.setWindowFlag(Qt.WindowMaximizeButtonHint, True)

        self.tabs = QTabWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.tabs)
        self._rebuild_tabs()

        close = QAction(self)
        # Esc and Ctrl+W both close a dialog on Windows; the Mac's Cmd+W
        # becomes Ctrl+W rather than being dropped.
        close.setShortcuts([QKeySequence(Qt.Key_Escape),
                            QKeySequence("Ctrl+W")])
        close.triggered.connect(self.close)
        self.addAction(close)

        config.subscribe(self._on_config_change)

        self._preview_timer = QTimer(self)
        self._preview_timer.timeout.connect(self._advance_preview)
        self._motion_timer = QTimer(self)
        self._motion_timer.timeout.connect(self._step_motion)

    # ------------------------------------------------------------ lifecycle

    def present(self):
        """Bring the window up, wherever it was left.

        `activateWindow` as well as `show`: a window raised from a tray icon
        does not take focus on its own, and a settings window you have to
        click before you can type in is a settings window that feels broken.
        """
        if not self.isVisible():
            self.show()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()

    def showEvent(self, event):
        super().showEvent(event)
        self._preview_timer.start(int(1000 / previews.PREVIEW_FPS))
        self._motion_timer.start(1900)

    def hideEvent(self, event):
        # Nothing here is worth a timer while the window is not on screen —
        # a settings window left open behind other work should cost nothing.
        self._preview_timer.stop()
        self._motion_timer.stop()
        for demo in self.motion_demos:
            demo.stop()
        super().hideEvent(event)

    def _advance_preview(self):
        self.preview_phase = (self.preview_phase + 0.02) % 1.0
        for demo in self.demos:
            demo.refresh(self.preview_phase)
        self._repaint_swatches()

    def _step_motion(self):
        for demo in self.motion_demos:
            demo.step()

    def _repaint_swatches(self):
        ratio = self.devicePixelRatioF()
        for code, swatch in self.style_swatches.items():
            swatch.setPixmap(previews.gradient_swatch(
                code, self.preview_phase, ratio=ratio))

    # ---------------------------------------------------------------- tabs

    def _rebuild_tabs(self):
        """Redraw the tabs after the contents change, staying put.

        Folding a group open rebuilds the page under the cursor, so the
        scroll position and the selected tab both have to survive —
        landing back at the top would lose the very control somebody just
        reached for.
        """
        selected = self.tabs.currentIndex()
        offsets = []
        for i in range(self.tabs.count()):
            page = self.tabs.widget(i)
            bar = page.verticalScrollBar() if isinstance(page, QScrollArea) else None
            offsets.append(bar.value() if bar else 0)

        self.controls = {}
        self.value_labels = {}
        self.lang_boxes = {}
        self.style_boxes = {}
        self.style_swatches = {}
        self.demos = []
        self.motion_demos = []

        self.tabs.blockSignals(True)
        while self.tabs.count():
            widget = self.tabs.widget(0)
            self.tabs.removeTab(0)
            widget.deleteLater()

        for title, populate in self._tab_specs():
            builder = _Builder(WIDTH - 24)
            populate(builder)
            self.value_labels.update(builder.value_labels)
            self.demos.extend(builder.demos)
            self.motion_demos.extend(builder.motion_demos)
            self.tabs.addTab(builder.finish(), title)
        self.tabs.blockSignals(False)

        if 0 <= selected < self.tabs.count():
            self.tabs.setCurrentIndex(selected)
        for i, offset in enumerate(offsets):
            if i < self.tabs.count():
                page = self.tabs.widget(i)
                if isinstance(page, QScrollArea):
                    # After layout, or the restore lands against a stale
                    # scroll range and stops short.
                    QTimer.singleShot(
                        0, lambda p=page, o=offset:
                        p.verticalScrollBar().setValue(o))
        self._sync_enabled_states()
        self._repaint_swatches()

    def _tab_specs(self):
        return (
            (t("가사", "Lyrics"), self._tab_lyrics),
            (t("모양", "Look"), self._tab_look),
            (t("일반", "General"), self._tab_general),
        )

    # ------------------------------------------------------------------ tabs

    def _tab_lyrics(self, b):
        """What is shown, in the order you meet it."""
        b.section(t("한 곡이 이렇게 보입니다", "A song looks like this"))
        b.demo(DEMO_LINES)
        b.note(t("아래를 바꾸면 이 예시가 그대로 따라 바뀝니다.",
                 "Change anything below and this follows along."))

        b.section(t("가사 아래에 함께 보여줄 것", "Underneath each line"))
        self.controls["translate_enabled"] = b.switch(
            t("번역", "Translation"),
            config.get("translate_enabled"), self.toggle_translate)
        self.controls["target_lang"] = b.popup(
            t("번역할 언어", "Into"), [native_name(c) for c, _ in LANGUAGES],
            [code for code, _ in LANGUAGES].index(config.get("target_lang")),
            self.change_target_lang, indent=INDENT)
        models = textproc.local_models()
        self._local_models = models
        self.controls["translate_model"] = b.popup(
            t("번역기", "Translator"), [ONLINE_ENGINE()] + models,
            ([""] + models).index(config.get("translate_model"))
            if config.get("translate_model") in ([""] + models) else 0,
            self.change_translate_model, indent=INDENT)
        if models:
            b.note(t("내 컴퓨터의 모델은 곡 전체를 읽고 옮겨서 훨씬 자연스럽습니다. "
                     "곡이 바뀔 때 몇 초 걸리고, 그동안은 가사만 나옵니다.",
                     "A model on your PC reads the whole song before it "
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
            config.get("romanize_enabled"), self.toggle_romanize)
        self.controls["romanize_current_only"] = b.switch(
            t("지금 부르는 줄에만", "Only on the line being sung"),
            config.get("romanize_current_only"),
            self.toggle_rom_current_only, indent=INDENT)
        self.reading_demo = b.demo(
            self._reading_lines(), row_h=DEMO_GROUP_ROW_H, group=True)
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
                native_name(code), code in known,
                lambda on, c=code: self.toggle_skip_lang(c, on))
        self.controls["lang_search"] = b.combo(
            t("언어 찾아서 추가", "Add another"),
            [native_name(c) for c, _ in LANGUAGES], self.add_known_lang)

        b.section(t("창보다 긴 가사", "Lines too long for the window"))
        self.controls["lyric_overflow"] = b.popup(
            t("긴 가사는", "Long lines"),
            [t(ko, en) for _, ko, en in OVERFLOW_MODES],
            [code for code, _, _ in OVERFLOW_MODES].index(
                geometry.overflow_mode()),
            self.change_overflow)
        self.controls["lyric_max_lines"] = b.slider(
            t("몇 줄까지", "At most"), 2, 3,
            max(2, config.get("lyric_max_lines")), self.change_max_lines,
            key="lyric_max_lines", unit=t("줄", " lines"), indent=INDENT)
        b.demo(LONG_LINE, row_h=DEMO_WRAP_ROW_H, follow_overflow=True)
        b.note(t("한 줄로 쭉 — 창이 가사에 맞춰 늘어납니다. 화면보다 긴 줄은 "
                 "그때만 줄바꿈합니다.\n"
                 "줄바꿈 — 아래로 넘겨 보여줍니다. 뮤지컬 곡에 좋습니다.\n"
                 "자르기 — 넘치는 부분을 … 로 자릅니다.",
                 "One long line — the window grows to fit. A line wider than "
                 "the screen wraps, but only then.\n"
                 "Wrap — carries on underneath. Good for show tunes.\n"
                 "Cut — ends the line with an ellipsis."))

        b.section(t("가사가 넘어가는 시점", "Timing"))
        track = player_mod.now_playing()
        self.controls["sync_offset"] = b.slider(
            t("가사를 앞당기기", "Shift lyrics earlier"), -3000, 3000,
            round(config.sync_offset_for(track) * 1000),
            self.change_sync_offset, key="sync_offset", unit="ms")
        self.sync_note = b.live_note(self._sync_target_text())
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
                [(t("모두 잊기", "Forget them all"), self.forget_offsets)])

        b.section(t("곡이 끝난 뒤", "After the last line"))
        self.controls["show_credits"] = b.switch(
            t("크레딧 보여주기", "Roll the credits"),
            config.get("show_credits"), self.toggle_credits)
        b.demo(CREDIT_LINES, row_h=CREDIT_ROW_H, credit=True)
        b.note(t("가사보다 작게, 단색으로 나오고 이름이 길면 몇 줄이든 나눠 "
                 "보여줍니다. 크레딧이 없는 곡은 곡 제목과 아티스트로 "
                 "마무리합니다.",
                 "Set small and in one flat colour, and a long list of names "
                 "takes as many lines as it needs. Songs without credits "
                 "close on the title and artist."))

    def _tab_look(self, b):
        """Type, colour, glass and motion — all one question: how it looks."""
        b.section(t("미리보기", "Preview"))
        b.demo([(PREVIEW_SAMPLE, PREVIEW_TEXT_SIZE, 1.0)])

        b.section(t("글자", "Type"))
        from PySide6.QtGui import QFontDatabase
        families = [""] + sorted(QFontDatabase.families())
        self._families = families
        current = config.get("font_family")
        index = families.index(current) if current in families else 0
        self.controls["font_family"] = b.popup(
            t("글꼴", "Typeface"),
            [t("시스템 기본", "System")] + families[1:], index,
            self.change_font_family)
        self._draw_font_menu(self.controls["font_family"], families)
        b.note(t("목록의 이름은 그 글꼴로 그려집니다. 눌러서 훑어보세요.",
                 "Each name is drawn in its own face. Open it and scroll."))

        self.controls["font_bold"] = b.switch(
            t("굵게", "Bold"), config.get("font_bold"), self.toggle_bold)
        self.controls["font_size"] = b.slider(
            t("가사 크기", "Lyrics"), 10, 32, config.get("font_size"),
            self.change_font_size, key="font_size", unit="pt")
        self.controls["sub_font_size"] = b.slider(
            t("번역·발음 크기", "Translation and pronunciation"),
            SUB_SIZE_RANGE[0], SUB_SIZE_RANGE[1],
            config.get("sub_font_size"), self.change_sub_size,
            key="sub_font_size", unit="pt", indent=INDENT)
        self._sub_ratio = (config.get("sub_font_size")
                           / max(config.get("font_size"), 1))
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
            config.get("adaptive_contrast"), self.toggle_adaptive)
        b.note(t("가사 뒤가 밝으면 어두운 글자로, 어두우면 밝은 글자로 "
                 "바뀝니다. 줄마다 따로 판단해서 한 줄만 흰 창에 걸쳐도 "
                 "읽힙니다.",
                 "Dark type over a bright screen and the other way round, "
                 "judged for each line on its own — so one line crossing a "
                 "white window still reads."))
        # No permission button here. macOS needs Screen Recording to read
        # the desktop's brightness and can refuse it; Windows asks for
        # nothing, so a row offering to request it would be a button that
        # does nothing.

        self.controls["text_gradient"] = b.switch(
            t("그라데이션", "Gradient"),
            config.get("text_gradient"), self.toggle_gradient)
        self.controls["gradient_source"] = b.popup(
            t("어디서 색을 가져올지", "Colours from"),
            [t(ko, en) for _, ko, en in GRADIENT_SOURCES],
            [code for code, _, _ in GRADIENT_SOURCES].index(
                config.get("gradient_source")),
            self.change_gradient_source, indent=INDENT)
        self.controls["custom_color"] = b.color(
            t("직접 고른 색", "Your colour"), config.get("custom_color"),
            self.change_custom_color, indent=2 * INDENT,
            key="custom_color_label")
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
            box, swatch = b.style_choice(
                code, t(ko, en), code in pool,
                lambda on, c=code: self.toggle_style_pool(c, on),
                indent=INDENT)
            self.style_boxes[code] = box
            self.style_swatches[code] = swatch
        self.controls["gradient_angle"] = b.slider(
            t("각도", "Angle"), 0, 360, config.get("gradient_angle"),
            self.change_gradient_angle, key="gradient_angle", unit="°",
            indent=INDENT)

        self.controls["gradient_flow_bpm"] = b.switch(
            t("움직임을 곡 빠르기(BPM)에 맞추기", "Move in time with the song"),
            config.get("gradient_flow_bpm"), self.toggle_flow_bpm,
            indent=INDENT)
        self.controls["gradient_flow_beats"] = b.slider(
            t("몇 박자에 한 바퀴", "Beats per turn"), 1, 32,
            config.get("gradient_flow_beats"), self.change_flow_beats,
            key="gradient_flow_beats", unit=t("박", ""), indent=2 * INDENT)
        self.controls["gradient_flow_speed"] = b.slider(
            t("BPM을 못 찾았을 때", "When the tempo is unknown"), 2, 100,
            config.get("gradient_flow_speed"), self.change_flow_speed,
            key="gradient_flow_speed", unit="%", indent=2 * INDENT)

        b.section(t("유리 배경", "Glass"))
        self.controls["glass"] = b.switch(
            t("가사 뒤에 유리 깔기", "Rest the words on glass"),
            config.get("glass"), self.toggle_glass)
        from . import glass as glass_mod
        if not glass_mod.available():
            # Said plainly and with the reason, because there are two very
            # different reasons and only one of them is fixable.
            if not glass_mod.transparency_enabled():
                b.note(t("Windows 설정에서 '투명 효과'가 꺼져 있어 흐림 효과 "
                         "대신 진한 판으로 나옵니다. 설정 → 개인 설정 → 색에서 "
                         "켤 수 있습니다.",
                         "Transparency effects are switched off in Windows, "
                         "so the pane is drawn as a dark panel instead. Turn "
                         "them on in Settings → Personalisation → Colours."))
            else:
                b.note(t("이 Windows 버전은 아크릴 흐림 효과를 제공하지 않아 "
                         "진한 판으로 나옵니다.",
                         "This version of Windows has no acrylic blur, so "
                         "the pane is drawn as a dark panel instead."))
        self.controls["glass_clear"] = b.switch(
            t("더 맑게", "Clearer"), config.get("glass_clear"),
            self.toggle_glass_clear, indent=INDENT)
        self.controls["glass_tint_alpha"] = b.slider(
            t("어둡게 깔기", "Darken"), 0, 60,
            round(config.get("glass_tint_alpha") * 100),
            self.change_glass_tint, key="glass_tint_alpha", unit="%",
            indent=INDENT)
        self.controls["glass_on_light"] = b.popup(
            t("밝은 배경에서는", "Over a bright screen"),
            [t("진한 판으로 바꾸기", "Swap it for a dark panel"),
             t("그대로 유리", "Keep the glass")],
            0 if config.get("glass_on_light") != "glass" else 1,
            self.change_glass_on_light, indent=INDENT)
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
            config.get("animate"), self.toggle_animate)
        self.controls["motion_preset"] = b.popup(
            t("움직이는 방식", "Style"), self._motion_titles(),
            self._motion_index(), self.change_motion_preset, indent=INDENT)
        b.motion_demo()
        b.note(t("고른 방식 그대로 위에서 계속 움직입니다. 아홉 가지가 "
                 "빠르기와 튐 정도로 갈립니다.",
                 "The sample above really moves the way you picked. The nine "
                 "differ in speed and in how far they overshoot."))

        b.disclosure(t("직접 다듬기", "Tune it yourself"),
                     self.advanced_open, self.toggle_advanced)
        if not self.advanced_open:
            return

        self.controls["motion_response"] = b.slider(
            t("지속", "Duration"), 15, 100,
            round(config.get("motion_response") * 100), self.change_response,
            key="motion_response", indent=INDENT)
        self.controls["motion_damping"] = b.slider(
            t("탄성", "Springiness"), 50, 100,
            round(config.get("motion_damping") * 100), self.change_damping,
            key="motion_damping", indent=INDENT)
        b.note(t("지속을 올리면 천천히 움직이고, 탄성을 100으로 두면 목표를 "
                 "넘어가지 않습니다. 건드리면 '직접 설정'으로 바뀝니다.",
                 "Raise the duration to slow it down; at 100 springiness it "
                 "never passes its mark. Touching either switches to Custom."),
               indent=INDENT)
        b.buttons(
            t("지금 이 움직임을", "This motion"),
            [(t("이름 붙여 저장", "Save with a name"), self.save_motion),
             (t("선택한 것 삭제", "Delete the selected"), self.delete_motion)],
            indent=INDENT)
        b.note(t("저장하면 위 목록에 추가됩니다.",
                 "Saved motions join the list above."), indent=INDENT)

    def _tab_general(self, b):
        b.section(t("오버레이", "Overlay"))
        self.controls["enabled"] = b.switch(
            t("가사 표시", "Show lyrics"),
            config.get("enabled"), self.toggle_enabled)
        b.note(t("끄면 가사만 사라지고 앱은 알림 영역에 남아 있습니다.",
                 "Turns the words off. The app stays in the notification "
                 "area."))

        self.controls["launch_at_login"] = b.switch(
            t("로그인할 때 자동으로 켜기", "Open at sign-in"),
            launcher.is_enabled(), self.toggle_launch)
        b.note(t("Windows 설정 → 앱 → 시작 프로그램 목록에도 함께 나타나며, "
                 "거기서 꺼도 됩니다.",
                 "It also appears in Settings → Apps → Startup, and turning "
                 "it off there works too."))

        b.section(t("어디서 읽을지", "Where the music is"))
        self.controls["player"] = b.popup(
            t("재생 중인 앱", "Player"),
            [t("자동", "Whichever is playing"), "Spotify",
             t("음악", "Apple Music")],
            {"auto": 0, "spotify": 1, "music": 2}.get(
                config.get("player"), 0),
            self.change_player)
        b.note(t("자동은 지금 재생 중인 쪽을 따라갑니다. Windows의 재생 정보 "
                 "서비스에서 곡·재생 위치·앨범 커버를 함께 읽어옵니다.",
                 "Whichever is playing follows the one that is. The title, "
                 "the playhead and the album art all come from Windows' own "
                 "now-playing service."))

        b.section(t("자리", "Placement"))
        screens = self._screen_names()
        if len(screens) > 1:
            self._screens = screens
            self.controls["screen"] = b.popup(
                t("어느 화면에", "Which display"),
                [t("주 모니터", "The primary display")] + screens,
                (screens.index(config.get("screen")) + 1
                 if config.get("screen") in screens else 0),
                self.change_screen)
        self.controls["corner"] = b.popup(
            t("화면 어느 쪽에", "Corner"),
            [t(ko, en) for _, ko, en in CORNERS],
            [code for code, _, _ in CORNERS].index(config.get("corner")),
            self.change_corner)
        self.controls["margin_top"] = b.slider(
            t("위아래 여백", "Space above or below"), 0, 200,
            config.get("margin_top"), self.change_margin_top,
            key="margin_top", unit="pt", indent=INDENT)
        self.controls["margin_right"] = b.slider(
            t("좌우 여백", "Space from the side"), 0, 200,
            config.get("margin_right"), self.change_margin_right,
            key="margin_right", unit="pt", indent=INDENT)
        b.note(t("가로 폭은 설정할 것이 없습니다 — 곡의 가장 긴 가사에 맞춰 "
                 "저절로 정해집니다. 왼쪽 모서리를 고르면 가사도 왼쪽으로 "
                 "정렬됩니다. 작업 표시줄은 알아서 피합니다.",
                 "There is no width to set — the window takes what the song's "
                 "longest line needs. Choosing a left corner aligns the "
                 "words left as well. The taskbar is kept clear on its own."))

        b.section(t("언어", "Language"))
        self.controls["ui_language"] = b.popup(
            t("이 창의 언어", "This window"),
            [t("Windows 설정 따라가기", "Follow Windows"), "한국어", "English"],
            {"": 0, "ko": 1, "en": 2}.get(config.get("ui_language"), 0),
            self.change_ui_language)
        b.note(t("가사를 어떤 언어로 번역할지는 '가사' 탭에서 정합니다.",
                 "Which language lyrics are translated into is on the "
                 "Lyrics tab."))

        b.section(t("앱", "About"))
        if updates.configured():
            self.controls["auto_update"] = b.switch(
                t("새 버전이 나오면 알려주기", "Tell me about new versions"),
                config.get("auto_update"), self.toggle_auto_update)
            b.note(t("하루에 한 번 확인합니다. 받은 앱이 같은 개발자의 서명을 "
                     "갖고 있을 때만 설치합니다.",
                     "Checked once a day. A download is only installed when "
                     "it carries the same developer's signature as this app."))

        b.buttons(t("둘러보기", "The tour"),
                  [(t("처음부터 다시 보기", "Show it again"),
                    self.replay_tutorial)])
        b.buttons(t("설정", "Settings"),
                  [(t("모두 기본값으로", "Reset everything"),
                    self.reset_settings)])
        b.note(t("바꾼 것을 전부 처음 상태로 되돌립니다. 저장한 움직임과 "
                 "'내가 아는 언어' 도 함께 초기화됩니다.",
                 "Puts every setting back the way it shipped, including "
                 "saved motions and the languages you marked as known."))
        from ..core import safety
        b.buttons(t("기록", "Log"),
                  [(t("기록 파일 열기", "Open the log"), self.open_log)])
        b.note(t(f"버전 {app_version()}\n"
                 f"문제가 생기면 기록이 {safety.LOG_PATH} 에 남습니다.",
                 f"Version {app_version()}\n"
                 f"If something goes wrong, the log is at {safety.LOG_PATH}"))
