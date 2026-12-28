#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Link the ARM64 utility only with the chosen REC station's existing runtime.
set -euo pipefail
[[ $# == 2 ]] || { echo 'usage: build.sh STATION NEW_DIR' >&2; exit 2; }
s=$(realpath -e "$1")
mkdir "$2"
b=$(realpath -e "$2")
src=$(realpath -e "$(dirname "$0")/exchange.c")
cc=aarch64-linux-gnu-gcc
TMPDIR="$b" nice -n 15 "$cc" -std=gnu11 -O2 -fPIE -pie -fstack-protector-strong \
    -Wall -Wextra -Werror -Wl,-z,noexecstack,-z,relro,-z,now \
    -I"$s/sys/usr/include/aarch64-linux-gnu" -I"$s/sys/usr/include" \
    -L"$s/link" -Wl,-rpath-link,"$s/run" "$src" "$s/run/libcrypto.so.3" -o "$b/yudi-exchange"
aarch64-linux-gnu-readelf -h "$b/yudi-exchange" | grep 'Machine:.*AArch64'
aarch64-linux-gnu-readelf -d "$b/yudi-exchange" | grep 'NEEDED'
sha256sum "$src" "$0" "$s/run"/{ld-linux-aarch64.so.1,libc.so.6,libcrypto.so.3} "$b/yudi-exchange" > "$b/inputs.sha256"
