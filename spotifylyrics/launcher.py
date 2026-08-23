"""Launch-at-login via a per-user LaunchAgent."""

import os
import plistlib
import subprocess
import sys

LABEL = "com.spotifylyrics.overlay"
PLIST_PATH = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")


def _entry_point():
    """Absolute path to the script that starts the overlay."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(root, "run.py")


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

    plist = {
        "Label": LABEL,
        "ProgramArguments": [sys.executable, _entry_point()],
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
