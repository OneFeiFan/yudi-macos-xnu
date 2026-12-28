#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build only the replacement controller and the exact public archive it serves.
set -euo pipefail
[[ $# == 3 || $# == 4 ]] || { echo 'usage: build.sh STATION FILE9_BUILD NEW_DIR [DESKTOP_CLIENT_DIR]' >&2; exit 2; }
s=$(realpath -e "$1")
base=$(realpath -e "$2")
self=$(realpath -e "$(dirname "$0")")
d=$(dirname "$self")
(cd "$s/run" && sha256sum --strict --quiet -c ../RUN.sha256)
for n in ld-linux-aarch64.so.1 libc.so.6 libcrypto.so.3; do
    cmp "$base/user/$n" "$s/run/$n"
done
mkdir "$3"
out=$(realpath -e "$3")
export TMPDIR="$out"
extra=()
if [[ $# == 4 ]]; then extra=(--desktop-client "$(realpath -e "$4")"); fi
python3 -IB "$self/stage.py" stage "$base/sources" "$out/sources" "${extra[@]}"
mkdir "$out/user"
chmod 755 "$out/user"
install -m 755 "$s/run/ld-linux-aarch64.so.1" "$out/user/"
install -m 644 "$s/run/"{libc.so.6,libcrypto.so.3} "$out/sources/Yudi-Exchange.zip" "$out/user/"
nice -n 15 aarch64-linux-gnu-gcc -std=gnu11 -O2 -Werror -Wall -Wextra -fPIE -pie \
    -fstack-protector-strong -Wl,-z,noexecstack,-z,relro,-z,now \
    -I"$out/sources" -I"$self" -I"$d" \
    -I"$s/sys/usr/include/aarch64-linux-gnu" -I"$s/sys/usr/include" \
    -L"$s/link" -Wl,-rpath-link,"$s/run" "$out/sources/authorize.c" \
    "$s/run/libcrypto.so.3" -o "$out/user/yudi-file-picked"
chmod 755 "$out/user/yudi-file-picked"
LC_ALL=C aarch64-linux-gnu-readelf -h "$out/user/yudi-file-picked" | grep 'Machine:.*AArch64'
sha256sum "$self"/{build.sh,read-only.h,stage.py} "$d"/{flow.h,owner.h,Exchange.command,choose.pl,README.md} \
    "$d"/../../../LICENSE "$d/../rec-files.py" "$d"/../../installer/network/rec-files.h \
    "$s"/RUN.sha256 "$base"/sources/{authorize.c,exchange.c} "$out"/sources/* "$out"/user/* > "$out/inputs.sha256"
sha256sum "$out/user/"{Yudi-Exchange.zip,yudi-file-picked}
