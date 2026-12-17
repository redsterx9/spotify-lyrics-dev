"""Start at login, the way Windows does it.

macOS installs a LaunchAgent plist and asks launchctl to bootstrap it.
Windows has no equivalent and does not want one: the convention here is a
value under the Run key, which the shell reads at sign-in. It is the same
mechanism the Settings app's "Startup" page lists and lets people turn off,
so an app that uses it is visible and controllable where a Windows user
expects to look — which a scheduled task or a service would not be.
"""

import os
import sys
import winreg

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "SpotifyLyrics"


def _command():
    """What the shell should run at sign-in, or None if we cannot name it.

    Frozen, `sys.executable` is our own .exe and that is the whole answer.
    From source it is python.exe, which on its own would start an
    interpreter and nothing else, so the script has to come with it — and
    `pythonw.exe` is used where it exists so signing in does not flash a
    console window.

    Quoted because Program Files has a space in it and the Run key is
    parsed as a command line. Unquoted, Windows would look for
    `C:\\Program.exe`.
    """
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'

    root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    script = os.path.join(root, "run.py")
    if not os.path.exists(script):
        return None

    runner = sys.executable
    windowless = os.path.join(os.path.dirname(runner), "pythonw.exe")
    if os.path.exists(windowless):
        runner = windowless
    return f'"{runner}" "{script}"'


def is_enabled():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            winreg.QueryValueEx(key, VALUE_NAME)
        return True
    except OSError:
        return False


def set_launch_at_login(enabled):
    """Add or remove the Run entry. Returns True on success.

    Only ever HKCU. Writing the machine-wide key would need elevation and
    would turn the app on for everybody who signs into this PC, which is
    not what a checkbox in one person's settings should do.
    """
    if not enabled:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass
        except OSError:
            return False
        return True

    command = _command()
    if command is None:
        # Nothing real to point the shell at. Saying so is the whole fix:
        # the caller turns the switch back off instead of leaving it on
        # over an entry that can never start anything.
        return False

    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                                winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, command)
        return True
    except OSError:
        return False
