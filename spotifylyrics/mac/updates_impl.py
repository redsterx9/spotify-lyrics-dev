"""What "signed by the same developer" means on a Mac, and how to swap builds.

The half of updating that could not be shared. `core.updates` asks the feed
and compares version numbers; this decides whether the thing that came back
is allowed to run, which here means codesign and a Team ID.

That check is not a formality — it is the only thing standing between a
hijacked feed and handing this Mac somebody else's program to run.
"""

import os
import plistlib
import shutil
import subprocess
import tempfile
import urllib.request

from ..core import safety


def _bundle_path():
    """Path of the .app we are running from, or None if we are a script."""
    here = os.path.abspath(__file__)
    marker = ".app/Contents/"
    index = here.find(marker)
    if index < 0:
        return None
    return here[:index + 4]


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
