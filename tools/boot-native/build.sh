#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: bash tools/boot-native/build.sh NEW_DIR}
common=$here/../../vendor/anland/common
flags=()
for name in YUDI_REC_KEYBOARD YUDI_REC_PEN YUDI_REC_AUDIO YUDI_REC_ACCESSIBILITY; do
    case "${!name-0}" in
        0) ;;
        1) flags+=("-D$name=1") ;;
        *) echo "$name must be 0 or 1" >&2; exit 2 ;;
    esac
done
if [[ ${YUDI_REC_AUDIO:-0} == 1 ]]; then flags+=(-pthread); fi
mkdir "$out"
bin=$out/yudi-native-display
nice -n 15 aarch64-linux-gnu-gcc "${flags[@]}" -std=gnu11 -O2 -Wall -Wextra -Werror -fstack-protector-strong \
    -static -Wl,-z,noexecstack -I"$common" -I/usr/include/libdrm \
    "$here/native.c" "$common/socket_utils.c" -o "$bin"
aarch64-linux-gnu-strip "$bin"
aarch64-linux-gnu-readelf -h "$bin" | grep -q 'Machine:.*AArch64'
if aarch64-linux-gnu-readelf -l "$bin" | grep -q INTERP; then exit 1; fi
sha256sum "$bin"
