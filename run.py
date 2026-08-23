#!/usr/bin/env python3
"""Entry point for the Spotify lyrics overlay.

    python3 run.py              start (or open settings if already running)
    python3 run.py --settings   open the settings window
    python3 run.py --tutorial   show the walkthrough again
    python3 run.py --on         show the lyrics
    python3 run.py --off        hide the lyrics
    python3 run.py --toggle     flip between the two
    python3 run.py --quit       stop the running app
    python3 run.py --doctor     report why the overlay is not showing
"""

import sys

from spotifylyrics.app import main

if __name__ == "__main__":
    main(sys.argv[1:])
