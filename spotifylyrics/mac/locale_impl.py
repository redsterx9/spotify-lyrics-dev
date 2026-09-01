"""What languages this Mac is set to, best first."""

from Foundation import NSLocale


def preferred_languages():
    """BCP-47 tags in the user's own order of preference.

    macOS keeps a real ordered list — somebody who reads Korean first and
    English second is telling the system exactly that — so this is not a
    guess dressed up as one. Windows answers the same shape from
    GetUserPreferredUILanguages.
    """
    try:
        return [str(tag) for tag in (NSLocale.preferredLanguages() or [])]
    except Exception:
        return []
