#!/bin/bash
# Checks that every machine-code file in a built .app carries the chips we
# meant to ship — and nothing else.
#
#   tools/check_arch.sh "dist/Spotify Lyrics.app" universal2
#   tools/check_arch.sh "dist/Spotify Lyrics.app" x86_64
#
# One overlooked file is enough to break the app on a chip we promised to
# support: a bundle that is universal everywhere except a single .so will
# launch on Intel and then die the moment that module is imported. So this
# walks the whole tree rather than trusting the main executable.
set -e

APP="$1"
WANT="${2:-universal2}"
[ -d "$APP" ] || { echo "  없는 앱: $APP"; exit 1; }

case "$WANT" in
    universal2) EXPECT="arm64 x86_64" ;;
    x86_64)     EXPECT="x86_64" ;;
    arm64)      EXPECT="arm64" ;;
    *) echo "  모르는 arch: $WANT"; exit 1 ;;
esac

total=0
bad=0
while IFS= read -r -d '' f; do
    # Mach-O only: the bundle is mostly .py and data, and file(1) is the
    # cheapest way to tell them apart without guessing from the name.
    case "$(file -b "$f")" in
        *Mach-O*) ;;
        *) continue ;;
    esac
    total=$((total + 1))
    got=$(lipo -archs "$f" 2>/dev/null | tr ' ' '\n' | sort | tr '\n' ' ')
    got="${got% }"
    if [ "$got" != "$EXPECT" ]; then
        bad=$((bad + 1))
        echo "  ✗ [$got] ${f#$APP/Contents/}"
    fi
done < <(find "$APP/Contents" -type f -print0)

if [ "$bad" != "0" ]; then
    echo "  ✗ $WANT 빌드인데 $bad/$total 개가 다릅니다"
    exit 1
fi
echo "  ✓ Mach-O $total 개 전부 $WANT ($EXPECT)"
