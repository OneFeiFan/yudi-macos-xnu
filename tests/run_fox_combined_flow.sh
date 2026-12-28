#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run from the checkout root. No radio, TCP listener or mounted disk needed.
set -euo pipefail
[[ $# == 4 ]] || { echo 'usage: STATION FILE_BUILD PAIRED_REC_FILES NEW_OUTPUT_DIR' >&2; exit 2; }
station=$(realpath -e "$1")
export YUDI_FILE9_BUILD YUDI_FILE9_KIT YUDI_PICK_BUILD YUDI_RADIO_LIBS QEMU_AARCH64 TMPDIR
YUDI_FILE9_BUILD=$(realpath -e "$2")
YUDI_FILE9_KIT=$(realpath -e "$3")
QEMU_AARCH64=${QEMU_AARCH64:-$(command -v qemu-aarch64-static)}
test -x "$QEMU_AARCH64"
YUDI_RADIO_LIBS="$station/run"
mkdir -m 700 "$4"
YUDI_PICK_BUILD=$(realpath -e "$4")
TMPDIR=$YUDI_PICK_BUILD
nice -n 15 aarch64-linux-gnu-gcc -std=gnu11 -O2 -Wall -Wextra -Werror -Wno-unused-parameter \
    -DYUDI_WIFI_ROUTE=1 -DYUDI_REC_RESOLVER -I"$YUDI_FILE9_BUILD/sources" \
    -Itools/boot-menu/files -I"$station/sys/usr/include/aarch64-linux-gnu" \
    -I"$station/sys/usr/include" -L"$station/link" -Wl,-rpath-link,"$YUDI_RADIO_LIBS" \
    tests/fox_combined_flow.c "$YUDI_RADIO_LIBS/libslirp.so.0" -o "$YUDI_PICK_BUILD/flow"
python3 -IB tests/test_fox_combined_flow.py -v
