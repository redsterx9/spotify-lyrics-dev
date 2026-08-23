#!/bin/bash
# Builds the app and wraps it for handing to someone.
#   ./package.sh            -> dist/Spotify 가사 1.0.0.zip  (the .app alone)
#
# The zip holds one thing: the app. No installer, no Terminal, no Python to
# install first — drag it to Applications and open it.
set -e
cd "$(dirname "$0")"

VERSION=$(grep '^VERSION = ' setup.py | sed 's/.*"\(.*\)".*/\1/')
APP="dist/Spotify Lyrics.app"
OUT="dist/Spotify 가사 $VERSION.zip"

./tools/build_app.sh "$@"

rm -f "$OUT"
# ditto, not zip: it is the only one that keeps the signature and the
# symlinks inside the frameworks intact.
ditto -c -k --keepParent "$APP" "$OUT"

echo
echo "보낼 파일: $OUT  ($(du -h "$OUT" | cut -f1))"
