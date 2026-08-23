#!/bin/bash
# Builds "Spotify 가사.app", signs it, and (with credentials) notarises it.
#
#   ./tools/build_app.sh                signed with whatever identity exists
#   ./tools/build_app.sh --notarize     also submits to Apple for notarising
#
# Selling this needs a "Developer ID Application" certificate from the paid
# Apple Developer Program. A plain "Apple Development" certificate is enough
# to run it here but Gatekeeper will still refuse it on someone else's Mac.
set -e
cd "$(dirname "$0")/.."

PY=.venv/bin/python
[ -x "$PY" ] || { echo "먼저 .venv 를 만들어 주세요 (install.command)"; exit 1; }

echo "▸ 아이콘"
"$PY" tools/make_icon.py

echo "▸ 번들 빌드"
rm -rf build/bdist.macosx* build/lib "dist/Spotify Lyrics.app"
"$PY" setup.py py2app > build/py2app.log 2>&1 || { tail -20 build/py2app.log; exit 1; }

APP="dist/Spotify Lyrics.app"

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

if [ "$1" = "--notarize" ]; then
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

echo
if [ "$DISTRIBUTABLE" = "0" ]; then
    echo "⚠︎ 이 서명으로는 남의 맥에서 Gatekeeper 가 막습니다."
    echo "  받는 사람은 오른쪽 클릭 → 열기 로 한 번 열어야 합니다."
fi
du -sh "$APP"
