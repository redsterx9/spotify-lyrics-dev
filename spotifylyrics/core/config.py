"""Persisted user settings, shared by the overlay and the settings window."""

import json
import os

from . import paths

# Asked of `paths` rather than spelled out, so the same file lands in
# ~/.config on a Mac and in %APPDATA% on Windows without either of those
# spellings appearing here.
CONFIG_DIR = paths.config_dir()
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
# A running copy watches this file so a second launch can hand it a command
# — the way in when the menu bar is too full to show our icon.
TRIGGER_PATH = os.path.join(CONFIG_DIR, "trigger")

DEFAULTS = {
    # Overlay
    "enabled": True,
    "launch_at_login": False,
    "show_dock_icon": False,
    "show_menu_icon": True,
    "tutorial_seen": False,
    "auto_update": True,
    "update_skipped": "",     # a version the user chose not to take
    "corner": "top-right",  # top-left | top-right | bottom-left | bottom-right
    # Which display. "" follows the menu bar, which is the one most people
    # mean by "the main screen"; otherwise a display's own name.
    "screen": "",
    # Which app to read playback from: auto | spotify | music
    "player": "auto",
    "margin_top": 2,
    "margin_right": 4,
    "animate": True,
    "motion_preset": "apple",  # apple | youtube | custom
    "motion_response": 0.50,
    "motion_damping": 0.86,
    # User-saved curves: [{"name":…, "response":…, "damping":…}]
    "saved_motions": [],
    "glass": False,
    "glass_tint_alpha": 0.0,
    "glass_clear": True,
    # What a row does when the desktop behind it is bright.
    #   plate — trade the glass for a flat dark panel and keep the words
    #           at full brightness and saturation
    #   glass — stay glass, and let the words go dark to survive the white
    "glass_on_light": "plate",
    # Text
    "font_family": "",  # "" means the system font
    "font_size": 15,
    "font_bold": False,
    "sub_font_size": 12,
    # Colour
    "adaptive_contrast": True,
    "text_gradient": True,
    "gradient_source": "album",  # auto | album | custom
    "gradient_style": "random",  # random | 아래 pool 의 모양들
    # Two still shapes and one that drifts. Every animated style repaints
    # the words 24 times a second, which measured at ten times the cost of
    # a still one — not a price to charge somebody who never asked for it.
    # All ten are one tick away in 설정 → 모양.
    "gradient_pool": ["linear", "radial", "flow"],
    "gradient_angle": 0,
    "gradient_flow_speed": 45,
    "gradient_flow_bpm": True,
    "gradient_flow_beats": 8,  # percent of the ramp per second
    "custom_color": "#7AC8FF",
    # Lyrics handling
    "show_credits": True,
    "sync_offset": 0.0,      # seconds; + shows lines sooner
    # Every lyric file carries its own lead or lag, so the right answer is
    # per song and not per person — the old comment said as much while the
    # setting stayed global, and a listener who lined one track up threw
    # the next one out. Keyed by artist and title; `sync_offset` above is
    # what a song without an entry gets.
    "sync_offsets": {},
    "lyric_overflow": "wrap",  # truncate | extend | wrap
    "lyric_max_lines": 2,      # how deep "wrap" goes
    # Translation
    # "" means "follow the Mac". The first run resolves it to whatever the
    # system is set to — shipping this as "ko" meant everyone on earth was
    # greeted in Korean and had their lyrics translated into it.
    "ui_language": "",
    "translate_enabled": True,
    "target_lang": "",
    # "" = 온라인 번역기. 아니면 이 이름의 로컬 모델(Ollama)에 맡긴다.
    "translate_model": "",
    # Filled in on first run: your own language plus English, since the
    # English-speaking world's pop catalogue needs no gloss for most people.
    "skip_langs": [],
    # Romanization
    "romanize_enabled": False,
    "romanize_current_only": True,
}

# Everything the translator will target or recognise, for the search field.
LANGUAGES = [
    ("ko", "한국어"), ("en", "영어"), ("ja", "일본어"), ("zh", "중국어"),
    ("es", "스페인어"), ("fr", "프랑스어"), ("de", "독일어"), ("ru", "러시아어"),
    ("pt", "포르투갈어"), ("it", "이탈리아어"), ("id", "인도네시아어"),
    ("th", "태국어"), ("vi", "베트남어"), ("ar", "아랍어"), ("hi", "힌디어"),
    ("tr", "튀르키예어"), ("pl", "폴란드어"), ("nl", "네덜란드어"),
    ("sv", "스웨덴어"), ("no", "노르웨이어"), ("da", "덴마크어"),
    ("fi", "핀란드어"), ("cs", "체코어"), ("el", "그리스어"),
    ("he", "히브리어"), ("hu", "헝가리어"), ("ro", "루마니아어"),
    ("uk", "우크라이나어"), ("ms", "말레이어"), ("tl", "타갈로그어"),
    ("bn", "벵골어"), ("fa", "페르시아어"), ("sw", "스와힐리어"),
    ("mn", "몽골어"), ("ne", "네팔어"), ("si", "싱할라어"),
    ("ta", "타밀어"), ("ur", "우르두어"), ("bg", "불가리아어"),
    ("hr", "크로아티아어"), ("sr", "세르비아어"), ("sk", "슬로바키아어"),
    ("lt", "리투아니아어"), ("lv", "라트비아어"), ("et", "에스토니아어"),
]

# Shown as checkboxes even when not yet chosen, so the list is never empty.
COMMON_LANGUAGES = ["ko", "en", "ja", "zh", "es", "fr"]

LANGUAGE_NAMES = dict(LANGUAGES)

# Shown in the first-run picker: nobody scanning for their own language
# recognises it spelled out in someone else's.
NATIVE_NAMES = {
    "ko": "한국어", "en": "English", "ja": "日本語", "zh": "中文",
    "es": "Español", "fr": "Français", "de": "Deutsch", "ru": "Русский",
    "pt": "Português", "it": "Italiano", "id": "Bahasa Indonesia",
    "th": "ไทย", "vi": "Tiếng Việt", "ar": "العربية", "hi": "हिन्दी",
    "tr": "Türkçe", "pl": "Polski", "nl": "Nederlands", "sv": "Svenska",
    "no": "Norsk", "da": "Dansk", "fi": "Suomi", "cs": "Čeština",
    "el": "Ελληνικά", "he": "עברית", "hu": "Magyar", "ro": "Română",
    "uk": "Українська", "ms": "Bahasa Melayu", "tl": "Tagalog",
    "bn": "বাংলা", "fa": "فارسی", "sw": "Kiswahili", "mn": "Монгол",
    "ne": "नेपाली", "si": "සිංහල", "ta": "தமிழ்", "ur": "اردو",
    "bg": "Български", "hr": "Hrvatski", "sr": "Српски",
    "sk": "Slovenčina", "lt": "Lietuvių", "lv": "Latviešu",
    "et": "Eesti",
}


# The same list written in English, for when the interface is.
ENGLISH_NAMES = {
    "ko": "Korean", "en": "English", "ja": "Japanese", "zh": "Chinese",
    "es": "Spanish", "fr": "French", "de": "German", "ru": "Russian",
    "pt": "Portuguese", "it": "Italian", "id": "Indonesian", "th": "Thai",
    "vi": "Vietnamese", "ar": "Arabic", "hi": "Hindi", "tr": "Turkish",
    "pl": "Polish", "nl": "Dutch", "sv": "Swedish", "no": "Norwegian",
    "da": "Danish", "fi": "Finnish", "cs": "Czech", "el": "Greek",
    "he": "Hebrew", "hu": "Hungarian", "ro": "Romanian",
    "uk": "Ukrainian", "ms": "Malay", "tl": "Tagalog", "bn": "Bengali",
    "fa": "Persian", "sw": "Swahili", "mn": "Mongolian", "ne": "Nepali",
    "si": "Sinhala", "ta": "Tamil", "ur": "Urdu", "bg": "Bulgarian",
    "hr": "Croatian", "sr": "Serbian", "sk": "Slovak", "lt": "Lithuanian",
    "lv": "Latvian", "et": "Estonian",
}


# A separator no artist or title contains — U+241F is the printable stand-in
# for the unit separator, and it is not a character anybody types.
OFFSET_SEP = "\u241f"


def offset_key(artist, title):
    return f"{artist}{OFFSET_SEP}{title}"


def _gloss_table():
    """Language names in whatever the interface speaks."""
    from .i18n import ui_language
    return ENGLISH_NAMES if ui_language() == "en" else LANGUAGE_NAMES


def language_gloss(code):
    """Just the name, in the interface's language."""
    return _gloss_table().get(code, code)


def native_name(code):
    """The language's own name, with ours alongside when they differ.

    Someone scanning for their language wants to see it written the way
    they write it — but a Korean reader wants "日本語 (일본어)" and an
    English one wants "日本語 (Japanese)".
    """
    own = NATIVE_NAMES.get(code)
    ours = _gloss_table().get(code, code)
    if not own or own == ours:
        return ours
    return f"{own} ({ours})"

def match_language(typed):
    """Find a language from whatever the listener typed or picked.

    The combo boxes are filled with `native_name()` — "日本語 (일본어)" — and
    the settings window used to look the answer up against LANGUAGE_NAMES,
    which holds "일본어" alone. Nothing but Korean ever matched, so the
    search field silently did nothing. One lookup, used by both windows.
    """
    typed = (typed or "").strip()
    if not typed:
        return None
    for code, name in LANGUAGES:
        if typed in (name, code, native_name(code)) or typed.lower() == code:
            return code
    return None


# Only these have a dedicated romanizer.
ROMANIZABLE = [
    ("ja", "일본어"),
    ("zh", "중국어"),
    ("ko", "한국어"),
]


class Config:
    def __init__(self):
        self._data = dict(DEFAULTS)
        self._listeners = []
        self.load()

    def load(self):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as fh:
                stored = json.load(fh)
            for key, value in stored.items():
                if key in DEFAULTS:
                    self._data[key] = value
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            os.makedirs(CONFIG_DIR, exist_ok=True)
            with open(CONFIG_PATH, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, ensure_ascii=False, indent=2)
        except OSError:
            pass

    def get(self, key):
        return self._data.get(key, DEFAULTS.get(key))

    def resolve_language(self, system_lang):
        """Fill in the language-shaped blanks on first run.

        These cannot be defaults in the table above: the right answer is
        whatever Mac the app has been opened on, and that is not known
        until it opens.
        """
        if not self._data.get("target_lang"):
            self._data["target_lang"] = system_lang
        if not self._data.get("skip_langs"):
            known = [system_lang]
            if "en" not in known:
                known.append("en")
            self._data["skip_langs"] = known
        self.save()

    def reset(self):
        """Back to the shipped defaults, language blanks and all.

        Thirty-odd controls and no way out of them was the gap; the two
        language keys are re-resolved rather than left empty so the next
        read does not greet somebody in a language they do not speak.
        """
        from .i18n import reading_language
        self._data = dict(DEFAULTS)
        self.resolve_language(reading_language())
        self.save()
        for listener in self._listeners:
            listener(None)

    def sync_offset_for(self, track):
        """This song's offset, or the one every other song gets."""
        if track:
            stored = (self._data.get("sync_offsets") or {}).get(
                offset_key(*track))
            if stored is not None:
                try:
                    return float(stored)
                except (TypeError, ValueError):
                    pass
        return float(self._data.get("sync_offset") or 0.0)

    def set_sync_offset_for(self, track, seconds):
        """Remember an offset for one song, or forget it when it is zero."""
        if not track:
            self.set("sync_offset", seconds)
            return
        offsets = dict(self._data.get("sync_offsets") or {})
        key = offset_key(*track)
        if abs(seconds) < 0.001:
            offsets.pop(key, None)
        else:
            offsets[key] = seconds
        self.set("sync_offsets", offsets)

    def set(self, key, value):
        if self._data.get(key) == value:
            return
        self._data[key] = value
        self.save()
        for listener in self._listeners:
            listener(key)

    def subscribe(self, listener):
        self._listeners.append(listener)


config = Config()
