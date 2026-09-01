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
    python3 run.py --help       this list

On Windows the same commands are spelled `SpotifyLyrics.exe --settings`
and so on; nothing about the command line differs between the two.
"""

import sys

from spotifylyrics.app import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
