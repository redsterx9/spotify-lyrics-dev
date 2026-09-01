"""Bundle entry point. Kept separate from run.py so the .app and the
command line can differ later without either learning about the other."""

import sys

from spotifylyrics.app import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]) or 0)
