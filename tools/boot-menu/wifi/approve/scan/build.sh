#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
[[ $# == 1 && ! -e $1 && ! -L $1 ]] || { echo "usage: build.sh NEW_OUTFILE" >&2; exit 2; }
umask 077
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p -- "$(dirname -- "$1")"
tmp=$(mktemp "$1.XXXXXXXX")
trap 'rm -f -- "$tmp"' EXIT
export LC_ALL=C
aarch64-linux-gnu-gcc -std=gnu11 -Os -Wall -Wextra -Werror -fstack-protector-strong \
  -D_FORTIFY_SOURCE=2 -fPIE -static-pie -ffunction-sections -fdata-sections \
  -Wl,--gc-sections,-z,noexecstack,-z,relro,-z,now "$here/offers.c" -o "$tmp"
aarch64-linux-gnu-readelf -h "$tmp" | grep -q 'Machine:.*AArch64'
aarch64-linux-gnu-readelf -h "$tmp" | grep -q 'Type:.*DYN'
if aarch64-linux-gnu-readelf -l "$tmp" | grep -q 'INTERP' ||
   aarch64-linux-gnu-readelf -d "$tmp" | grep -q 'NEEDED' ||
   aarch64-linux-gnu-nm "$tmp" | grep -E ' yw_join_open$' >/dev/null; then
    echo 'Unexpected executable dependencies or selection code' >&2
    exit 1
fi
aarch64-linux-gnu-strip --strip-unneeded "$tmp"
chmod 0700 "$tmp"
ln -- "$tmp" "$1"
