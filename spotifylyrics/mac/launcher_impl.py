"""Launch-at-login via a per-user LaunchAgent."""

import os
import plistlib
import subprocess
import sys

LABEL = "com.spotifylyrics.overlay"
PLIST_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")


def _bundle_path():
    """The .app we are running from, or None if we are a plain script."""
    here = os.path.abspath(__file__)
    marker = ".app/Contents/"
    index = here.find(marker)
    return here[:index + 4] if index >= 0 else None


def _program_arguments():
    """What launchd should run, or None if we cannot name anything real.

    Inside the bundle there is no run.py to point at — the sources live
    several directories deeper, under Contents/Resources/lib — and the old
    guess named a file that does not exist. launchd accepted the job
    happily, the switch stayed on, and nothing ever started at login.
    """
    bundle = _bundle_path()
    if bundle is not None:
        try:
            with open(os.path.join(bundle, "Contents", "Info.plist"), "rb") as fh:
                name = plistlib.load(fh).get("CFBundleExecutable")
        except (OSError, ValueError):
            name = None
        if name:
            binary = os.path.join(bundle, "Contents", "MacOS", name)
            if os.path.exists(binary):
                return [binary]
        return None

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(root, "run.py")
    if not os.path.exists(script):
        return None
    return [sys.executable, script]


def is_enabled():
    return os.path.exists(PLIST_PATH)


def set_launch_at_login(enabled):
    """Install or remove the LaunchAgent. Returns True on success."""
    if not enabled:
        subprocess.run(
            ["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"],
            capture_output=True,
        )
        try:
            os.remove(PLIST_PATH)
        except FileNotFoundError:
            pass
        except OSError:
            return False
        return True

    arguments = _program_arguments()
    if arguments is None:
        # Nothing real to point launchd at. Saying so is the whole fix:
        # the caller turns the switch back off instead of leaving it on
        # over a job that can never start.
        return False

    plist = {
        "Label": LABEL,
        "ProgramArguments": arguments,
        "RunAtLoad": True,
        "KeepAlive": False,
        "ProcessType": "Interactive",
    }
    try:
        os.makedirs(os.path.dirname(PLIST_PATH), exist_ok=True)
        with open(PLIST_PATH, "wb") as fh:
            plistlib.dump(plist, fh)
    except OSError:
        return False

    subprocess.run(
        ["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"],
        capture_output=True,
    )
    result = subprocess.run(
        ["launchctl", "bootstrap", f"gui/{os.getuid()}", PLIST_PATH],
        capture_output=True,
    )
    return result.returncode == 0
