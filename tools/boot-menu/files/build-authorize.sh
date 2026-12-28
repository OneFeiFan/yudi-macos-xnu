#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Offline build only. The controller runs on demand, never as a service.
set -euo pipefail
[[ $# == 2 ]] || { echo 'usage: build-authorize.sh STATION NEW_DIR' >&2; exit 2; }
s=$(realpath -e "$1")
d=$(realpath -e "$(dirname "$0")")
(cd "$s/run" && sha256sum --strict --quiet -c ../RUN.sha256)
mkdir "$2"
b=$(realpath -e "$2")
TMPDIR="$b" nice -n 15 aarch64-linux-gnu-gcc -std=gnu11 -O2 -fPIE -pie -fstack-protector-strong \
    -Wall -Wextra -Werror -Wl,-z,noexecstack,-z,relro,-z,now \
    -I"$s/sys/usr/include/aarch64-linux-gnu" -I"$s/sys/usr/include" \
    -L"$s/link" -Wl,-rpath-link,"$s/run" "$d/authorize.c" "$s/run/libcrypto.so.3" \
    -o "$b/yudi-file-authorize"
aarch64-linux-gnu-readelf -h "$b/yudi-file-authorize" | grep 'Machine:.*AArch64'
aarch64-linux-gnu-readelf -d "$b/yudi-file-authorize" | grep 'NEEDED'
sha256sum "$d"/{authorize.c,exchange.c,flow.h,build-authorize.sh} \
    "$d/../../installer/network/rec-files.h" "$s"/{RUN.sha256,run/libcrypto.so.3} \
    "$b/yudi-file-authorize" > "$b/inputs.sha256"
