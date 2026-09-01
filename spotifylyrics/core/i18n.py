"""Which language the app itself speaks, and the words for it.

Two languages are in the binary, side by side at each call site:

    label = t("가사 표시", "Show lyrics")

A key table would put the Korean in one file and the English in another and
the code in a third, and every one of the three would rot separately. With
both readings in the line that uses them, a change to one is a change to
the other, and nothing can silently fall out of date.
"""

from . import platform as _platform
from .config import config

SUPPORTED = ("ko", "en")


def _preferred():
    """The user's languages, best first, asked of whichever system we are on.

    macOS answers with NSLocale.preferredLanguages; Windows answers with
    GetUserPreferredUILanguages. Both hand back BCP-47 tags in the same
    order of preference, so everything below this line is shared.
    """
    try:
        return list(_platform.locale().preferred_languages() or [])
    except Exception:
        return []


def system_language():
    """The language the system is set to, as one of ours."""
    for tag in _preferred():
        code = str(tag).split("-")[0].split("_")[0].lower()
        if code in SUPPORTED:
            return code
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
    for tag in _preferred():
        code = str(tag).split("-")[0].split("_")[0].lower()
        if code:
            return code
    return "en"
