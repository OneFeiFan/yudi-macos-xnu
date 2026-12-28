#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Isolated FILE-8 build. Never patch the working REC or a paired runtime.
set -euo pipefail
[[ $# == 2 ]] || { echo 'usage: build-pick.sh STATION NEW_DIR' >&2; exit 2; }
s=$(realpath -e "$1")
d=$(realpath -e "$(dirname "$0")")
t="$d/../../../tests"
(cd "$s/run" && sha256sum --strict --quiet -c ../RUN.sha256)
mkdir "$2"
b=$(realpath -e "$2")
export TMPDIR="$b"
stage="$b/sources"
python3 -B "$d/pick-stage.py" "$stage"
mkdir "$b/user"
cp "$s/run"/{ld-linux-aarch64.so.1,libc.so.6,libcrypto.so.3} "$b/user"
chmod 755 "$b/user/ld-linux-aarch64.so.1"
opts=(-std=gnu11 -O2 -Wall -Wextra -Werror -fPIE -pie -fstack-protector-strong
      -Wl,-z,noexecstack,-z,relro,-z,now -I"$stage" -I"$d"
      -I"$s/sys/usr/include/aarch64-linux-gnu" -I"$s/sys/usr/include"
      -L"$s/link" -Wl,-rpath-link,"$s/run")
cc() { nice -n 15 aarch64-linux-gnu-gcc "${opts[@]}" "$@"; }
cc "$stage/authorize.c" "$s/run/libcrypto.so.3" -o "$b/user/yudi-file-picked"
for input in xnu_net.c fox_files_flow.c; do
    src="$stage/$input"; output=yudi-net-pick
    if [[ "$input" == fox_files_flow.c ]]; then src="$t/$input"; output=flow; fi
    cc -DYUDI_REC_RESOLVER -DYUDI_WIFI_ROUTE=1 -Wno-unused-parameter \
      "$src" "$s/run/libslirp.so.0" -o "$b/$output"
done
cp "$stage/guest.sh" "$b/guest.sh"
chmod 755 "$b/guest.sh" "$b/user" "$b/user/ld-linux-aarch64.so.1" "$b/user/yudi-file-picked"
chmod 644 "$b/user/libc.so.6" "$b/user/libcrypto.so.3"
for item in "$b/flow" "$b/yudi-net-pick" "$b/user/yudi-file-picked"; do
    LC_ALL=C aarch64-linux-gnu-readelf -h "$item" | grep 'Machine:.*AArch64'
    LC_ALL=C aarch64-linux-gnu-readelf -d "$item" | grep 'NEEDED'
done
nice -n 15 c++ -std=c++17 -O2 -Wall -Wextra -Werror -I"$d" "-ffile-prefix-map=$t=tests" "$t/fox_files_pick.cpp" -o "$b/picker"
sha256sum "$d"/{build-pick.sh,pick-stage.py,pick-net.h,pick.hpp,flow.h,owner.h,exchange.c,authorize.c,xnu-net-flow.patch,rec-files-route.patch} \
  "$d"/../wifi/{xnu-net-route.patch,guest.sh} "$d"/../../installer/network/{xnu_net.c,rec-files.h} \
  "$s"/{RUN.sha256,run/libslirp.so.0} "$t"/{fox_files_flow.c,fox_files_pick.cpp} \
  "$stage"/* "$b"/{flow,yudi-net-pick,guest.sh,picker} "$b/user"/* > "$b/inputs.sha256"
