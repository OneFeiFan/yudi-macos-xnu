#!/bin/bash
# SPDX-License-Identifier: MIT
# Build a self-contained diagnostic pair. No modifications to the work disk or system driver.
set -euo pipefail
umask 077
v=$(dirname "$(realpath "$0")")
fixtures=$(realpath "$1")
probe=$(realpath "$2")
o=$(realpath -m "$3")
mkdir -m700 "$o"
cd "$o"
cp "$fixtures"/{test.heic,test.hevc,image.annexb,input.yuv} .
cp "$probe/cache-probe" .
flags=(-std=gnu11 -Wall -Wextra -Werror -O2 -fstack-protector-strong)
aarch64-linux-gnu-gcc "${flags[@]}" -static -DVIDC_WORKER "$v/host.c" "$v/vidc-test.c" -o yudi-bridge
cc "${flags[@]}" -DREPLAY_ONLY "$v/host.c" -o host-test
cc "${flags[@]}" -DREPLAY_ONLY "$v/guest.c" -o guest-test
clang "${flags[@]}" -target arm64-apple-macos26.0 -isysroot "$SDK" -c "$v/guest.c" -o guest.o
"$PREFIX/bin/arm64-apple-darwin20.0.0-ld" -arch arm64 -platform_version macos 26.0 26.1 \
    -syslibroot "$SDK" -dead_strip -o guest-decode guest.o -framework CoreVideo \
    -framework CoreFoundation -framework CoreGraphics -framework ImageIO -lSystem
"$SIGN" sign --config-file /dev/null guest-decode
tar --format=ustar --owner=0 --group=0 --mtime=@0 -cf - cache-probe guest-decode test.heic test.hevc | gzip -n > guest.tgz
sha256sum yudi-bridge test.hevc image.annexb guest.tgz cache-probe guest-decode > sha256
cat sha256
python3 -IB "$v/replay.py"
