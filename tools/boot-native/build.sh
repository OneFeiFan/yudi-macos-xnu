#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: bash tools/boot-native/build.sh NEW_DIR}
common=$here/../../vendor/anland/common
mkdir "$out"
bin=$out/yudi-native-display
nice -n 15 aarch64-linux-gnu-gcc -std=gnu11 -O2 -Wall -Wextra -Werror -fstack-protector-strong \
    -static -Wl,-z,noexecstack -I"$common" -I/usr/include/libdrm \
    "$here/native.c" "$common/socket_utils.c" -o "$bin"
aarch64-linux-gnu-strip "$bin"
aarch64-linux-gnu-readelf -h "$bin" | grep -q 'Machine:.*AArch64'
if aarch64-linux-gnu-readelf -l "$bin" | grep -q INTERP; then exit 1; fi
sha256sum "$bin"
