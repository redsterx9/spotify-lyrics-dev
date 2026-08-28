"""py2app recipe. Build with tools/build_app.sh, not by hand.

Everything the app needs is copied inside the bundle — Python itself, the
frameworks, the romanizers — so the person receiving it drags one icon to
Applications and that is the entire installation.
"""

from setuptools import setup

# The bundle file is named in ASCII and only *displays* the Korean name.
# codesign and notarytool both stumble over non-ASCII bundle paths, and a
# build that cannot be signed cannot be sold.
BUNDLE_NAME = "Spotify Lyrics"
DISPLAY_NAME = "Spotify 가사"
VERSION = "1.0.2"

setup(
    app=["main.py"],
    name=BUNDLE_NAME,
    data_files=[],
    options={
        "py2app": {
            "iconfile": "build/AppIcon.icns",
            "packages": ["spotifylyrics", "pykakasi", "pypinyin",
                         "korean_romanizer", "anyascii", "requests", "PIL"],
            "includes": ["objc", "AppKit", "Foundation", "Quartz"],
            # Nothing here draws with Tk, and its frameworks are a nest of
            # symlinks that codesign trips over.
            "excludes": ["tkinter", "Tkinter", "test", "unittest",
                         "pydoc_data", "numpy"],
            "plist": {
                # py2app names the .app file after CFBundleName, so that
                # one stays ASCII; Finder shows CFBundleDisplayName.
                "CFBundleName": BUNDLE_NAME,
                "CFBundleDisplayName": DISPLAY_NAME,
                "CFBundleIdentifier": "com.spotifylyrics.overlay",
                "CFBundleShortVersionString": VERSION,
                "CFBundleVersion": VERSION,
                "NSHumanReadableCopyright": "",
                # A menu-bar app: no Dock icon unless the user asks for one.
                "LSUIElement": True,
                "LSMinimumSystemVersion": "11.0",
                # macOS shows these when it asks for permission, so they have
                # to say plainly what we want and why.
                "NSAppleEventsUsageDescription":
                    "지금 재생 중인 곡과 재생 위치를 알아내는 데 씁니다.",
                "NSAppleMusicUsageDescription":
                    "지금 재생 중인 곡을 알아내는 데 씁니다.",
            },
        }
    },
    setup_requires=["py2app"],
)
