"""Makes every dependency universal2, so one build runs on both chips.

Most of what the app links against already ships universal2 — PyObjC, the
python.org framework, charset-normalizer. A few projects publish one wheel
per chip instead, and a bundle is only as universal as its narrowest file:
those single-arch wheels are what pinned the .app to Apple Silicon.

For each of them this fetches *both* official wheels and lipo-joins them
into one universal2 wheel (delocate-merge), then installs that. The arm64
machine code inside is byte-for-byte the arm64 wheel's own — joining slices
does not recompile anything — so an Apple Silicon build is unaffected.

    .venv/bin/python tools/universal_deps.py          # fix the venv
    .venv/bin/python tools/universal_deps.py --check  # report only

Run by tools/build_app.sh; there is no need to call it by hand.
"""

import json
import re
import ssl
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
WHEELS = ROOT / "build" / "wheels"
TOOLENV = ROOT / "build" / "toolenv"

# A wheel tag ends in the chip it was compiled for when it is not universal.
SINGLE_ARCH = re.compile(r"macosx_\d+_\d+_(arm64|x86_64)$")

# The python.org framework ships no root certificates of its own, so urllib
# cannot verify pypi.org until it is handed the bundle certifi installed.
try:
    import certifi
    SSL = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    SSL = ssl.create_default_context()


def site_packages():
    hits = sorted(VENV.glob("lib/python3.*/site-packages"))
    if not hits:
        sys.exit("no .venv — run install.command first")
    return hits[0]


def single_arch_installs():
    """Installed distributions whose wheel covers only one chip."""
    found = []
    for info in sorted(site_packages().glob("*.dist-info")):
        wheel = info / "WHEEL"
        if not wheel.exists():
            continue
        for line in wheel.read_text().splitlines():
            if not line.lower().startswith("tag:"):
                continue
            tag = line.split(":", 1)[1].strip()
            if SINGLE_ARCH.search(tag):
                name, version = info.name[: -len(".dist-info")].rsplit("-", 1)
                found.append((name, version, tag))
                break
    return found


def wheel_urls(name, version, tag):
    """The arm64 and x86_64 wheels PyPI has for this exact build of this dist."""
    py, abi, _ = tag.split("-", 2)
    url = f"https://pypi.org/pypi/{name}/{version}/json"
    with urllib.request.urlopen(url, timeout=30, context=SSL) as response:
        data = json.load(response)

    picked = {}
    for entry in data["urls"]:
        filename = entry["filename"]
        if not filename.startswith(f"{name.replace('-', '_')}-{version}-{py}-{abi}-macosx"):
            continue
        for arch in ("arm64", "x86_64"):
            if filename.endswith(f"_{arch}.whl"):
                # Keep the lowest deployment target, matching what pip would take.
                picked.setdefault(arch, (filename, entry["url"]))
    return picked


def toolenv_delocate():
    """delocate lives in its own venv — it is a build tool, not a dependency."""
    merge = TOOLENV / "bin" / "delocate-merge"
    if not merge.exists():
        subprocess.run(["uv", "venv", str(TOOLENV), "--python", "3.14", "-q"], check=True)
        subprocess.run(["uv", "pip", "install", "-q", "--python",
                        str(TOOLENV / "bin" / "python"), "delocate"], check=True)
    return merge


def build_universal_wheel(name, version, tag, merge):
    urls = wheel_urls(name, version, tag)
    missing = {"arm64", "x86_64"} - urls.keys()
    if missing:
        sys.exit(f"✗ {name} {version}: PyPI has no {', '.join(sorted(missing))} wheel.\n"
                 f"  Intel cannot be supported without it — pin a version that has one.")

    source = WHEELS / "src"
    source.mkdir(parents=True, exist_ok=True)
    paths = {}
    for arch, (filename, url) in urls.items():
        target = source / filename
        if not target.exists():
            print(f"    받는 중: {filename}")
            with urllib.request.urlopen(url, timeout=120, context=SSL) as response:
                target.write_bytes(response.read())
        paths[arch] = target

    subprocess.run([str(merge), str(paths["arm64"]), str(paths["x86_64"]),
                    "-w", str(WHEELS)], check=True)
    made = sorted(WHEELS.glob(f"{name.replace('-', '_')}-{version}-*universal2.whl"))
    if not made:
        sys.exit(f"✗ {name}: delocate-merge produced no universal2 wheel")
    return made[-1]


def main():
    check_only = "--check" in sys.argv
    pending = single_arch_installs()

    if not pending:
        print("▸ 의존성: 전부 universal2")
        return

    print(f"▸ 한쪽 칩 전용 의존성 {len(pending)}개")
    for name, version, tag in pending:
        print(f"    {name} {version}  ({tag})")

    if check_only:
        sys.exit(1)

    merge = toolenv_delocate()
    built = [build_universal_wheel(n, v, t, merge) for n, v, t in pending]

    print("▸ universal2 로 교체")
    subprocess.run(["uv", "pip", "install", "--python", str(VENV / "bin" / "python"),
                    "--reinstall", "-q", *[str(w) for w in built]], check=True)

    left = single_arch_installs()
    if left:
        sys.exit(f"✗ 아직 한쪽 칩 전용: {', '.join(n for n, _, _ in left)}")
    print("  전부 universal2 확인")


if __name__ == "__main__":
    main()
