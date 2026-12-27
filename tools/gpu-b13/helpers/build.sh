#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Produce each half of the B13 acceptance bundle in a separate empty directory.
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
[[ $# == 3 && $3 =~ ^[0-9a-f]{40}$ ]] || { echo 'usage: build.sh android|macos NEW_DIR SOURCE_REVISION' >&2; exit 2; }
mkdir "$2"
out=$(cd "$2" && pwd)
case "$1" in
  android)
    ndk=${ANDROID_NDK_HOME:?Set ANDROID_NDK_HOME to NDK 27.0.12077973}
    grep -Eq '^Pkg.Revision *= *27[.]0[.]12077973[[:space:]]*$' "$ndk/source.properties"
    toolchain="$ndk/toolchains/llvm/prebuilt/linux-x86_64/bin"
    reader="$out/read-display-dmabuf"
    "$toolchain/clang" --target=aarch64-linux-android30 -O2 -std=c11 -Wall -Wextra -Werror -fPIE -pie \
        -Wl,-z,relro,-z,now,-z,max-page-size=16384 -o "$reader" "$src/read-display-dmabuf.c"
    "$toolchain/llvm-readelf" -h -l "$reader" | grep -F AArch64
    "$toolchain/llvm-readelf" -l "$reader" | grep -F /system/bin/linker64
    printf '%s\n' "$3" > "$out/ANDROID-REVISION"
    ;;
  macos)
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
    printf '%s\n' "$3" > "$out/PLAYER-REVISION"
    ;;
  *) exit 2;;
esac
