"""Checks whether a newer build has been published, and installs it.

Deliberately not Sparkle. Sparkle is the right answer for an app with a
signing identity and a server, and it brings a framework, an appcast, and
an EdDSA key to manage. This ships one JSON file and a zip next to it:

    { "version": "1.1.0",
      "url": "https://…/Spotify-Lyrics-1.1.0.zip",
      "notes": { "ko": "…", "en": "…" } }

The download is only ever accepted when it is signed by the same team as
the running app. That check is what makes this safe: without it, anyone
who could answer for that URL could hand the Mac a program to run.
"""

import json
import os
import plistlib
import shutil
import subprocess
import tempfile
import urllib.request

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
    """The running app's version, or None outside a bundle."""
    bundle = _bundle_path()
    if bundle is None:
        return None
    try:
        with open(os.path.join(bundle, "Contents", "Info.plist"), "rb") as fh:
            return plistlib.load(fh).get("CFBundleShortVersionString")
    except (OSError, ValueError):
        return None


def _bundle_path():
    """Path of the .app we are running from, or None if we are a script."""
    here = os.path.abspath(__file__)
    marker = ".app/Contents/"
    index = here.find(marker)
    if index < 0:
        return None
    return here[:index + 4]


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


def team_id(path):
    """Which developer signed the bundle at `path`."""
    try:
        out = subprocess.run(
            ["codesign", "-dv", "--verbose=4", path],
            capture_output=True, timeout=20,
            # Same reason as the playback state: the locale cannot be
            # trusted to be UTF-8, and this path routinely is not ASCII.
            encoding="utf-8", errors="replace",
        ).stderr
    except Exception:
        return None
    for line in out.splitlines():
        if line.startswith("TeamIdentifier="):
            value = line.split("=", 1)[1].strip()
            return None if value == "not set" else value
    return None


def download_and_stage(release):
    """Fetch the new build and check it before it is allowed anywhere.

    Returns the path of a verified bundle ready to swap in, or None.
    """
    bundle = _bundle_path()
    if bundle is None:
        return None
    workspace = tempfile.mkdtemp(prefix="spotifylyrics-update-")
    archive = os.path.join(workspace, "update.zip")

    try:
        with urllib.request.urlopen(release["url"], timeout=120) as response:
            with open(archive, "wb") as fh:
                shutil.copyfileobj(response, fh)

        subprocess.run(["ditto", "-x", "-k", archive, workspace],
                       check=True, capture_output=True, timeout=180)
        fresh = next(
            (os.path.join(workspace, name) for name in os.listdir(workspace)
             if name.endswith(".app")),
            None,
        )
        if fresh is None:
            safety.log("[업데이트] 내려받은 파일에 앱이 없습니다")
            return None

        # The whole safety of this rests here. An unsigned or differently
        # signed build is refused, so a hijacked feed cannot hand us
        # somebody else's program.
        signed = subprocess.run(
            ["codesign", "--verify", "--strict", "--deep", fresh],
            capture_output=True, timeout=120,
        ).returncode == 0
        if not signed:
            safety.log("[업데이트] 서명이 올바르지 않아 취소했습니다")
            return None
        # Unknown counts as different. Read as `!=` alone, two unreadable
        # signatures both come back None, compare equal, and the one check
        # standing between a hijacked feed and running its code quietly
        # passes.
        mine, theirs = team_id(bundle), team_id(fresh)
        if mine is None or theirs is None or mine != theirs:
            safety.log("[업데이트] 서명한 개발자를 확인할 수 없어 취소했습니다"
                       if mine is None or theirs is None else
                       "[업데이트] 서명한 개발자가 달라 취소했습니다")
            return None

        return fresh
    except Exception as error:
        safety.log(f"[업데이트] 내려받기 실패: {error}")
        return None


def install(fresh):
    """Swap the verified bundle in and relaunch. Does not return."""
    bundle = _bundle_path()
    if bundle is None or fresh is None:
        return False
    script = (
        'sleep 1; '
        f'rm -rf "{bundle}.old"; '
        f'mv "{bundle}" "{bundle}.old" && '
        f'ditto "{fresh}" "{bundle}" && '
        f'rm -rf "{bundle}.old" && '
        f'open "{bundle}"'
    )
    subprocess.Popen(["/bin/sh", "-c", script])
    return True
