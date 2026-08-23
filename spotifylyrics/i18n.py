"""Which language the app itself speaks, and the words for it.

Two languages are in the binary, side by side at each call site:

    label = t("가사 표시", "Show lyrics")

A key table would put the Korean in one file and the English in another and
the code in a third, and every one of the three would rot separately. With
both readings in the line that uses them, a change to one is a change to
the other, and nothing can silently fall out of date.
"""

from Foundation import NSLocale

from .config import config

SUPPORTED = ("ko", "en")


def system_language():
    """The language macOS is set to, as one of ours."""
    try:
        for tag in NSLocale.preferredLanguages() or []:
            code = str(tag).split("-")[0].lower()
            if code in SUPPORTED:
                return code
    except Exception:
        pass
    return "en"


def ui_language():
    """What the interface speaks: the user's choice, else the system's."""
    chosen = config.get("ui_language")
    if chosen in SUPPORTED:
        return chosen
    return system_language()


def t(ko, en):
    """Pick the reading for the current interface language."""
    return en if ui_language() == "en" else ko


def reading_language():
    """A sensible default for what lyrics should be translated into.

    Falls back to the system language even when we do not speak it — we
    cannot write its interface, but Google can translate into it.
    """
    try:
        for tag in NSLocale.preferredLanguages() or []:
            code = str(tag).split("-")[0].lower()
            if code:
                return code
    except Exception:
        pass
    return "en"
