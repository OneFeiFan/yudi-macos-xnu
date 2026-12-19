#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Experimental arm64e Metal guest. No guest Vulkan ICD or private dylibs.
# Use a new output directory so a previously packaged plugin cannot leak in.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: build-metal-guest.sh NEW_OUTPUT_DIRECTORY}
src="$here/../xnu-cpu-metal/src"
plugin="$src/xnu-cpu-metal-bundle"
inc="$src/xnu-m2v-bridge/include"
sdk=$(xcrun --sdk macosx --show-sdk-path)
mkdir "$out"
out=$(cd "$out" && pwd)
obj="$out/objects"
bundle="$out/XnuCpuMetal.bundle"
exe="$bundle/Contents/MacOS/XnuCpuMetal"
probe="$out/cli/metal-surface"
mkdir -p "$obj" "$bundle/Contents/MacOS" "$out/cli"
cp "$plugin/Info.plist" "$bundle/Contents/"
python3 "$here/gen.py" "$inc/xnu_m2v.h" "$obj"

common=(-arch arm64e -isysroot "$sdk" -mmacosx-version-min=14.0 -O2
    -DXR_RING -DXR_XNU_MAP -I"$obj" -I"$inc" -F"$sdk/System/Library/PrivateFrameworks")
cc=(xcrun --sdk macosx clang "${common[@]}")
cxx=(xcrun --sdk macosx clang++ "${common[@]}")
for f in client xnu-view; do
    "${cc[@]}" -std=gnu11 -Werror=implicit-function-declaration -c "$here/$f.c" -o "$obj/$f.o"
done
"${cxx[@]}" -std=c++20 -fobjc-arc -fblocks -I"$plugin" -c "$plugin/XnuCpuMetalPlugin.mm" \
    -o "$obj/XnuCpuMetalPlugin.o"
"${cc[@]}" -fobjc-arc -fblocks -c "$here/metal-surface.m" -o "$obj/metal-surface.o"

# The test executable and the bundle share the same plugin and transport code.
link=("$obj/XnuCpuMetalPlugin.o" "$obj/client.o" "$obj/xnu-view.o"
    -framework Foundation -framework Metal -framework IOKit -framework IOSurface
    -framework IOGPU -framework CoreFoundation -lobjc)
"${cxx[@]}" -bundle "${link[@]}" -o "$exe"
"${cxx[@]}" "$obj/metal-surface.o" "${link[@]}" -o "$probe"
for f in "$exe" "$probe"; do
    [[ $(xcrun lipo -archs "$f") == arm64e ]]
    xcrun otool -L "$f" | awk '
        NR > 1 && $1 !~ /^\/(usr\/lib|System\/Library)\// {
            print "Unexpected dependency: " $1 > "/dev/stderr"
            exit 1
        }
        END { if (NR < 2) exit 1 }'
    xcrun nm -uj "$f" > "$obj/$(basename "$f").imports"
    if grep -E '^_xm2v_|^_vk' "$obj/$(basename "$f").imports" >&2; then exit 1; fi
done
xcrun nm -gjU "$exe" > "$obj/plugin.exports"
grep -Fxq '_OBJC_CLASS_$_XnuCpuMetalDevice' "$obj/plugin.exports"
grep -Fxq '_xm2v_device_open_direct' "$obj/plugin.exports"

# Match the project's local development signing and verification flow.
chmod -R u+rwX,go+rX,go-w "$bundle" "$out/cli"
codesign --force --sign - "$bundle"
codesign --verify --deep --strict "$bundle"
codesign --force --sign - "$probe"
codesign --verify --strict "$probe"
cd "$out"
COPYFILE_DISABLE=1 tar -czf XnuCpuMetal-arm64e.bundle.tar.gz XnuCpuMetal.bundle
shasum -a 256 XnuCpuMetal-arm64e.bundle.tar.gz cli/metal-surface > SHA256SUMS
