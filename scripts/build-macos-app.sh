#!/bin/bash
set -euo pipefail

if [[ "$(uname -s)" != Darwin ]]; then
    echo 'Build the macOS application on a Mac.' >&2
    exit 1
fi

root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$root"
work="$root/build/macos"
output="$root/dist"
venv="$work/venv"
python_bin="${PYTHON:-python3}"
mkdir -p "$work" "$output"

if [[ ! -x "$venv/bin/python" ]]; then
    "$python_bin" -m venv "$venv"
fi
python="$venv/bin/python"
"$python" -c 'import sys; sys.exit("Python 3.10+ is required." if sys.version_info < (3, 10) else 0)'
requirements="$root/packaging/requirements-macos.txt"
if command -v uv >/dev/null; then
    uv pip install --python "$python" -r "$requirements" pyinstaller==6.22.3
else
    "$python" -m ensurepip --upgrade
    "$python" -m pip install -r "$requirements" pyinstaller==6.22.3
fi

# Finish and verify both artifacts in a fresh directory before replacing a previous build.
stage="$(mktemp -d "$work/output.XXXXXX")"
trap 'rm -rf "$stage"' EXIT
"$python" -m PyInstaller --noconfirm --distpath "$stage" --workpath "$work/pyinstaller" packaging/macos.spec
app="$stage/LAN Remote.app"
executable="$app/Contents/MacOS/LAN Remote"
/usr/bin/plutil -lint "$app/Contents/Info.plist"
/usr/bin/codesign --verify --deep --strict "$app"
version="$(/usr/libexec/PlistBuddy -c 'Print CFBundleShortVersionString' "$app/Contents/Info.plist")"
reported_version="$("$executable" --version)"
if [[ "$reported_version" != "LAN Remote $version" ]]; then
    echo "Unexpected application version: $reported_version (expected $version)" >&2
    exit 1
fi

architecture="$("$python" -c 'import platform; print(platform.machine())')"
archive="LANRemote-$version-macOS-$architecture.zip"
/usr/bin/ditto -c -k --sequesterRsrc --keepParent "$app" "$stage/$archive"
if [[ -d "$output/LAN Remote.app" ]]; then
    mv "$output/LAN Remote.app" "$stage/previous.app"
fi
mv "$app" "$output/"
mv "$stage/$archive" "$output/"
printf '%s\n' "$output/LAN Remote.app" "$output/$archive"
