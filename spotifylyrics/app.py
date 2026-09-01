"""Entry point: works out which system this is and hands over.

Everything above this line in the call stack — `run.py`, `main.py`, the
packaged executable — is identical on both platforms. Everything below it
is not, and this is the one place that says so.

The command-line handling itself is shared, because it is the same set of
commands with the same meanings, and because it has to run *before* either
platform's UI is imported: `--doctor` exists precisely for machines where
something is wrong, and importing the whole window layer to print a
diagnostic is how a diagnostic ends up crashing on the fault it was written
to report.
"""

import sys

from .core import platform as _platform
from .core.config import TRIGGER_PATH
from .core import paths

USAGE = """Spotify lyrics overlay

    run                start, or open settings if a copy is already running
    --settings         open the settings window
    --tutorial         show the walkthrough again
    --on / --off       show or hide the lyrics
    --toggle           flip between the two
    --quit             stop the running app
    --doctor           report why the overlay is not showing
    --help             this text
"""

COMMANDS = {
    "--settings": "settings",
    "--on": "on",
    "--off": "off",
    "--toggle": "toggle",
    "--quit": "quit",
    "--tutorial": "tutorial",
}


def _send_trigger(command):
    """Leave a command where the running copy will find it.

    The way in when the app is already up and its tray icon or menu-bar
    item is not reachable — a full menu bar on macOS, a collapsed overflow
    area in the Windows notification tray.
    """
    paths.ensure(TRIGGER_PATH)
    with open(TRIGGER_PATH, "w", encoding="utf-8") as fh:
        fh.write(command)


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])

    if "--help" in argv or "-h" in argv:
        print(USAGE)
        return 0

    if "--doctor" in argv:
        # Runs on its own, without the lock: the point is to look at a
        # machine where the app is misbehaving, possibly while it runs.
        if _platform.WINDOWS:
            from .win import doctor
        else:
            from .mac import doctor
        doctor.run()
        return 0

    command = next((COMMANDS[a] for a in argv if a in COMMANDS), None)

    if _platform.WINDOWS:
        from .win import app as backend
    else:
        from .mac import app as backend
    return backend.run(command)


if __name__ == "__main__":       # pragma: no cover
    sys.exit(main() or 0)
