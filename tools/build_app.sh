#!/bin/bash
# Builds "Spotify 가사.app", signs it, and (with credentials) notarises it.
#
#   ./tools/build_app.sh                universal2 — runs native on both chips
#   ./tools/build_app.sh --arch=x86_64  Intel only
#   ./tools/build_app.sh --arch=arm64   Apple Silicon only
#   ./tools/build_app.sh --notarize     also submits to Apple for notarising
#
# universal2 is the default because it is what py2app already produces: the
# framework and PyObjC ship that way, so one bundle covers both chips and
# there is nothing to keep in sync. The single-chip options exist for a
# smaller download and are cut from that same bundle, never built apart.
#
# Selling this needs a "Developer ID Application" certificate from the paid
# Apple Developer Program. A plain "Apple Development" certificate is enough
# to run it here but Gatekeeper will still refuse it on someone else's Mac.
set -e
cd "$(dirname "$0")/.."

ARCH=universal2
NOTARIZE=0
for arg in "$@"; do
    case "$arg" in
        --arch=*)   ARCH="${arg#--arch=}" ;;
        --notarize) NOTARIZE=1 ;;
        *) echo "모르는 옵션: $arg"; exit 1 ;;
    esac
done
case "$ARCH" in
    universal2|x86_64|arm64) ;;
    *) echo "--arch 는 universal2 / x86_64 / arm64 중 하나입니다"; exit 1 ;;
esac

PY=.venv/bin/python
[ -x "$PY" ] || { echo "먼저 .venv 를 만들어 주세요 (install.command)"; exit 1; }

# A bundle is only as universal as its narrowest file. Some projects publish
# one wheel per chip; this joins those into universal2 ones before py2app
# copies them in. No-op once they are.
"$PY" tools/universal_deps.py

echo "▸ 아이콘"
"$PY" tools/make_icon.py

echo "▸ 번들 빌드"
rm -rf build/bdist.macosx* build/lib "dist/Spotify Lyrics.app"
"$PY" setup.py py2app > build/py2app.log 2>&1 || { tail -20 build/py2app.log; exit 1; }

APP="dist/Spotify Lyrics.app"

if [ "$ARCH" != "universal2" ]; then
    echo "▸ $ARCH 만 남기기"
    # ditto --arch runs lipo over every Mach-O in the tree and leaves the
    # symlinks in the frameworks alone. Cutting the universal bundle keeps
    # the two builds identical apart from the machine code; it is also why
    # this runs before signing, which must cover the bytes we ship.
    rm -rf "$APP.thin"
    ditto --arch "$ARCH" "$APP" "$APP.thin"
    rm -rf "$APP"
    mv "$APP.thin" "$APP"
fi

# Prefer a distribution certificate; fall back to whatever is on this Mac.
IDENTITY=$(security find-identity -v -p codesigning \
    | grep "Developer ID Application" | head -1 | sed 's/.*"\(.*\)"/\1/')
DISTRIBUTABLE=1
if [ -z "$IDENTITY" ]; then
    IDENTITY=$(security find-identity -v -p codesigning \
        | grep -o '"[^"]*"' | head -1 | tr -d '"')
    DISTRIBUTABLE=0
fi

if [ -n "$IDENTITY" ]; then
    echo "▸ 서명: $IDENTITY"
    # Inside out, never --deep. Apple deprecated --deep because it guesses
    # at nested code and silently signs the wrong things; the frameworks and
    # loadable modules are signed first, then the bundle that contains them.
    while IFS= read -r item; do
        codesign --force --timestamp --options runtime \
            --sign "$IDENTITY" "$item" >/dev/null 2>&1 \
            || echo "  건너뜀: ${item##*/}"
    done < <(find "$APP/Contents" \( -name "*.so" -o -name "*.dylib" \) -type f)

    for fw in "$APP/Contents/Frameworks/"*.framework; do
        [ -d "$fw" ] && codesign --force --timestamp --options runtime \
            --sign "$IDENTITY" "$fw" >/dev/null 2>&1
    done

    codesign --force --timestamp --options runtime \
        --entitlements build/entitlements.plist \
        --sign "$IDENTITY" "$APP"

    if codesign --verify --strict --deep "$APP" 2>/dev/null; then
        echo "  서명 확인 완료"
    else
        echo "  ⚠︎ 서명 검증 실패"
        codesign --verify --strict --deep "$APP" 2>&1 | head -3
    fi
else
    echo "▸ 서명 건너뜀 (인증서 없음)"
fi

if [ "$NOTARIZE" = "1" ]; then
    if [ "$DISTRIBUTABLE" = "0" ]; then
        echo "❌ 검토(notarize)에는 'Developer ID Application' 인증서가 필요합니다."
        echo "   유료 Apple Developer Program(연 \$99) 가입 후 발급됩니다."
        exit 1
    fi
    echo "▸ Apple 에 검토 요청 (몇 분 걸립니다)"
    ditto -c -k --keepParent "$APP" build/notarize.zip
    xcrun notarytool submit build/notarize.zip \
        --keychain-profile "spotifylyrics" --wait
    xcrun stapler staple "$APP"
    echo "  검토 완료 — 어느 맥에서든 바로 열립니다"
fi

echo "▸ 아키텍처 확인"
tools/check_arch.sh "$APP" "$ARCH" || exit 1

echo
if [ "$DISTRIBUTABLE" = "0" ]; then
    echo "⚠︎ 이 서명으로는 남의 맥에서 Gatekeeper 가 막습니다."
    echo "  받는 사람은 오른쪽 클릭 → 열기 로 한 번 열어야 합니다."
fi
du -sh "$APP"
