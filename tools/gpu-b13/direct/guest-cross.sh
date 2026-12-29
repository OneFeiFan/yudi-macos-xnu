#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Standalone arm64 caller. Never use its objects to install a system bundle.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "${1:?usage: guest-cross.sh NEW_OUT MACOS_SDK RED_AIR}")
sdk=$(realpath "${2:?missing MacOSX26.1.sdk}")
air=$(realpath "${3:?missing red.air from the matching server build}")
test -f "$sdk/SDKSettings.plist"
test "$(sha256sum < "$air" | cut -d' ' -f1)" = d280555b541c54f2d0f8622db6ff4f0c7045168ad8824360dc4a329e7ca36f51
YUDI_TU_SERVER=1 bash "$here/guest-air.sh" "$out" --prepare-only
b="$out/paired/source/xnulinux/gpu/xnu-m2v-remote"
inc="$b/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
plugin="$b/../xnu-cpu-metal/src/xnu-cpu-metal-bundle"
obj="$out/objects"
mkdir "$obj" "$out/cli"
python3 -B "$b/gen.py" "$inc/xnu_m2v.h" "$obj" >"$obj/gen.log"
args=(-target arm64-apple-macos14 -O2 -isysroot "$sdk" -DXR_RING -DXR_XNU_MAP -DYUDI_RED_AIR
    -I"$inc" -I"$obj" -F"$sdk/System/Library/PrivateFrameworks")
for name in client xnu-view; do
    clang-21 "${args[@]}" -std=gnu11 -Werror=implicit-function-declaration -c "$b/$name.c" -o "$obj/$name.o"
done
clang-21 "${args[@]}" -fobjc-arc -fblocks -c "$b/metal-surface.m" -o "$obj/metal-surface.o"
for src in "$b/guest-reader.mm" "$plugin/XnuCpuMetalPlugin.mm"; do
    clang++-21 "${args[@]}" -std=c++20 -fobjc-arc -fblocks -I"$plugin" -c "$src" \
        -o "$obj/$(basename "$src" .mm).o"
done
# A weak definition here can bind the reader to the writer's device after linking.
llvm-nm-21 --extern-only --defined-only "$obj/guest-reader.o" >"$obj/reader-exports"
if grep -Eq 'XcmWindowRecord|XcmWindowPublication' "$obj/reader-exports"; then
    echo 'Reader and Metal plugin must not share window handoff method symbols' >&2
    exit 1
fi
prog="$out/cli/metal-surface"
clang++-21 "${args[@]}" --ld-path="$(command -v ld64.lld-21)" \
    -Wl,-platform_version,macos,14.0,26.1 "$obj"/*.o -framework Foundation -framework Metal \
    -framework IOKit -framework IOSurface -framework IOGPU -framework CoreFoundation -lobjc -o "$prog"
llvm-nm-21 -u "$prog" >"$obj/imports"
if grep -Eq ' (_xm2v_|_vk[A-Z])' "$obj/imports"; then exit 1; fi
llvm-nm-21 --defined-only "$prog" >"$obj/defined"
grep -Fq '_OBJC_CLASS_$_XnuCpuMetalDevice' "$obj/defined"
grep -Fq '_yudi_claim_frame' "$obj/defined"
grep -Fq '_xm2v_device_open_direct' "$obj/defined"
llvm-objdump-21 --macho --dylibs-used "$prog" >"$obj/libraries"
awk 'NR>1 && $1 !~ /^\/(usr\/lib|System\/Library)\// {exit 1} END {if(NR<2)exit 1}' "$obj/libraries"
cp "$air" "$out/cli/red.air"
(cd "$out/cli"; sha256sum metal-surface red.air >SHA256SUMS; sha256sum -c SHA256SUMS)
