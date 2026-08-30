#!/bin/bash
# Builds the app and wraps it for handing to someone.
#   ./package.sh                   -> dist/Spotify 가사 1.0.0.zip
#   ./package.sh --arch=x86_64     -> dist/Spotify 가사 1.0.0 (인텔).zip
#   ./package.sh --arch=arm64      -> dist/Spotify 가사 1.0.0 (애플 실리콘).zip
#
# The plain form is universal2 and runs native on either chip, so it is the
# one to hand out. The other two are the same app with one chip cut away,
# for when a smaller download matters more than covering both.
#
# The zip holds one thing: the app. No installer, no Terminal, no Python to
# install first — drag it to Applications and open it.
set -e
cd "$(dirname "$0")"

VERSION=$(grep '^VERSION = ' setup.py | sed 's/.*"\(.*\)".*/\1/')
APP="dist/Spotify Lyrics.app"

# The universal build keeps the plain name it has always had — the update
# feed points at that file. Single-chip builds say so in the filename, so
# nobody has to run lipo to tell two downloads apart.
SUFFIX=""
for arg in "$@"; do
    case "$arg" in
        --arch=x86_64) SUFFIX=" (인텔)" ;;
        --arch=arm64)  SUFFIX=" (애플 실리콘)" ;;
    esac
done
OUT="dist/Spotify 가사 $VERSION$SUFFIX.zip"

./tools/build_app.sh "$@"

rm -f "$OUT"
# ditto, not zip: it is the only one that keeps the signature and the
# symlinks inside the frameworks intact.
ditto -c -k --keepParent "$APP" "$OUT"

echo
echo "보낼 파일: $OUT  ($(du -h "$OUT" | cut -f1))"
