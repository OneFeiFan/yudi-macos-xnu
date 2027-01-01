#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
umask 077
src=$(dirname "$(realpath "$0")")
out=$(realpath "$1")
cd "$out"
flags=(-Wall -Wextra -Werror -O2 -fstack-protector-strong)
aarch64-linux-gnu-gcc "${flags[@]}" -static "$src/stream.c" -o vidc-stream
cc "${flags[@]}" -DREPLAY_ONLY "$src/stream.c" -o replay-stream
clang -O2 -Wall -Werror -fobjc-arc -fblocks -fstack-protector-strong -target arm64-apple-macos26.0 \
    -isysroot "$SDK" -c "$src/main.m" -o client.o
"$PREFIX/bin/arm64-apple-darwin20.0.0-ld" -arch arm64 -platform_version macos 26.0 26.1 \
    -syslibroot "$SDK" -dead_strip -o me-client client.o -framework CoreVideo \
    -framework CoreFoundation -framework CoreMedia -framework Foundation -framework VideoToolbox \
    -framework MediaExtension -lobjc -lSystem
"$SIGN" sign --config-file /dev/null me-client
tar --format=ustar --owner=0 --group=0 --mtime=@0 -cf - me-client [0-7].heic 1-*.bin | gzip -n > guest.tgz
sha256sum guest.tgz me-client vidc-stream [12]-*.bin > sha256
head -3 sha256
python3 -IB "$src/replay.py"
