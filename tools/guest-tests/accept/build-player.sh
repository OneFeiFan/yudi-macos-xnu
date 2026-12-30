#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Build the independent AVFoundation witness on macOS.
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
[[ $# == 1 ]] || exit 2
mkdir "$1"
out=$(cd "$1" && pwd)
app="$out/YudiPlayback.app"
exe="$app/Contents/MacOS/yudi-video-playback"
mkdir -p "$app/Contents/MacOS"
cp "$src/Info.plist" "$app/Contents/"
plutil -lint "$app/Contents/Info.plist"
build_player() {
  xcrun --sdk macosx clang -arch "$1" -mmacosx-version-min=14.0 -O2 -fobjc-arc -fblocks \
    -Wall -Wextra -Werror=implicit-function-declaration "$src/playback.m" \
    -framework AppKit -framework AVFoundation -framework CoreMedia -framework CoreVideo \
    -framework CoreGraphics -framework IOSurface -framework QuartzCore -framework Foundation -o "$2"
}
build_player arm64 "$exe"
chmod -R u+rwX,go+rX,go-w "$app"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
test "$(xcrun lipo -archs "$exe")" = arm64
# The shipped app stays arm64. Intel runners can only exercise the
# CoreVideo contract with a temporary native build of the same source.
case "$(uname -m)" in
  arm64) "$exe" --check-pixel-format ;;
  x86_64)
    probe=$(mktemp -d)
    trap 'rm -f "$probe/player"; rmdir "$probe"' EXIT
    build_player x86_64 "$probe/player"
    "$probe/player" --check-pixel-format
    ;;
  *) echo 'Unsupported macOS build architecture' >&2; exit 1 ;;
esac
