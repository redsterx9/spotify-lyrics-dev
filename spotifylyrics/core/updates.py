"""Checks whether a newer build has been published.

Deliberately not Sparkle, and deliberately not a second thing on Windows.
Sparkle is the right answer for an app with a signing identity and a
server, and it brings a framework, an appcast, and an EdDSA key to manage.
This ships one JSON file and a zip next to it:

    { "version": "1.1.0",
      "url": "https://…/Spotify-Lyrics-1.1.0.zip",
      "notes": { "ko": "…", "en": "…" } }

Asking the feed, comparing version numbers and refusing a non-https URL are
the same job on either system, so they are here. What is *not* the same is
the sentence that makes any of this safe: a download is only ever run when
it is signed by the same developer as the running app. macOS answers that
with codesign and a Team ID; Windows answers it with Authenticode and a
publisher name. Both live behind `core.platform.updates()`.
"""

import json
import urllib.request

from . import platform as _platform
from .config import config
from . import safety

# Empty until there is somewhere real to ask. It used to hold a
# `.invalid` placeholder — a TLD the DNS system is required never to
# resolve — so the daily check could only ever fail, wrote a line into the
# log every time it did, and the switch offering to "tell me about new
# versions" quietly promised something no build could deliver. Empty is
# honest: `configured()` is False, nothing is checked, and the settings
# window leaves the switch out entirely.
FEED_URL = ""
TIMEOUT = 12


def configured():
    """Whether this build has an update channel at all."""
    return FEED_URL.startswith("https://")


def current_version():
    """The running app's version, or None outside a packaged build."""
    try:
        return _platform.updates().current_version()
    except Exception:
        return None


def _newer(candidate, installed):
    def parts(text):
        out = []
        for chunk in str(text or "0").split("."):
            digits = "".join(c for c in chunk if c.isdigit())
            out.append(int(digits) if digits else 0)
        return out
    a, b = parts(candidate), parts(installed)
    a += [0] * (len(b) - len(a))
    b += [0] * (len(a) - len(b))
    return a > b


def check(force=False):
    """Ask the feed what the latest version is.

    Returns the release dict when there is something newer, else None.
    """
    if not configured():
        return None
    if not force and not config.get("auto_update"):
        return None
    installed = current_version()
    if installed is None:
        return None                      # running from source; nothing to do

    try:
        request = urllib.request.Request(
            FEED_URL, headers={"User-Agent": f"SpotifyLyrics/{installed}"}
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            release = json.load(response)
    except Exception as error:
        safety.log(f"[업데이트] 확인 실패: {error}")
        return None

    if not _newer(release.get("version"), installed):
        return None
    if not str(release.get("url", "")).startswith("https://"):
        safety.log("[업데이트] https 가 아닌 주소는 받지 않습니다")
        return None
    return release


def download_and_stage(release):
    """Fetch the new build and check it before it is allowed anywhere.

    Returns the path of a verified build ready to swap in, or None. The
    checking is the platform's, because "signed by the same developer" is
    not one question with one answer on two operating systems.
    """
    try:
        return _platform.updates().download_and_stage(release)
    except Exception as error:
        safety.log(f"[업데이트] 내려받기 실패: {error}")
        return None


def install(staged):
    """Swap the verified build in and relaunch."""
    try:
        return bool(_platform.updates().install(staged))
    except Exception as error:
        safety.log(f"[업데이트] 설치 실패: {error}")
        return False
