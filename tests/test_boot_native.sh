#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
cd "$(dirname "$0")/.."
src=${1:?usage: bash tests/test_boot_native.sh ANLAND_GIT_OR_ARCHIVE}
rev=c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d
mkdir -p out
tmp=$(mktemp -d out/native-test-XXXXXXXX)
trap 'rm -rf -- "$tmp"' EXIT
if test -d "$src"; then
    git -C "$src" archive "$rev" libdisplay_producer common | tar xf - -C "$tmp"
else
    echo "8ac976cce3d228384de3eca55d76735855eb1eee37332687c389c8d2b102936b  $src" | sha256sum -c -
    tar xzf "$src" --strip-components=1 --wildcards -C "$tmp" '*/libdisplay_producer/*' '*/common/*'
fi
p=$tmp/libdisplay_producer
cmp "$p/protocol.h" vendor/anland/common/protocol.h
cmp "$p/anland_device.h" source/graphics/display-bridge/anland_device.h
nice -n 15 gcc -std=gnu11 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined \
    -fno-sanitize-recover=all -no-pie -I/usr/include/libdrm -I"$p" -Ivendor/anland/common \
    tests/test_boot_native.c "$p"/{anland_device,display_producer}.c vendor/anland/common/socket_utils.c \
    -Wl,--wrap=ioctl -o "$tmp/test"
nice -n 15 "$tmp/test" | tee "$tmp/results"
grep '^YUDI_NATIVE_FLIP ' "$tmp/results" | diff -u /dev/fd/3 - 3<<'EXPECTED'
YUDI_NATIVE_FLIP serial=1 slot=0 done_ns=10000000123 fenced=1
YUDI_NATIVE_FLIP serial=3 slot=0 done_ns=15000000123 fenced=1
YUDI_NATIVE_FLIP serial=4 slot=1 done_ns=20000000123 fenced=0
EXPECTED
gcc -std=gnu11 -Wall -Wextra -Werror -Wno-unused-function -O1 -g -fsanitize=address,undefined \
    -fno-sanitize-recover=all -no-pie -I/usr/include/libdrm -Isource/xnulinux/kexts/XnuDisplay \
    tests/test_cursor_plane.c -o "$tmp/cursor"
"$tmp/cursor"
