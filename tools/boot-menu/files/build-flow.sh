#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Isolated ARM64 candidate. Never install or modify the paired station.
set -euo pipefail
[[ $# == 2 || ( $# == 3 && $3 == --wifi-route ) ]] ||
    { echo 'usage: build-flow.sh STATION NEW_DIR [--wifi-route]' >&2; exit 2; }
s=$(realpath -e "$1")
d=$(realpath -e "$(dirname "$0")")
root=$(realpath -e "$d/../../..")
net="$root/tools/installer/network"
tests="$root/tests"
(cd "$s/run" && sha256sum --strict --quiet -c ../RUN.sha256)
echo "3cb06df7d1f88679ccf9ba69a83b266321ebf319ebbd3913d2cfb0569125cad7  $net/xnu_net.c" | sha256sum -c -
mkdir "$2"
b=$(realpath -e "$2")
export TMPDIR="$b"
stage=$(mktemp -d "$b/stage.XXXXXXXX")
cleanup() {
    rm -f -- "$stage/xnu_net.c" "$stage/xnu_net.c.rej"
    rm -f -- "$stage/rec-files-route.h" "$stage/rec-files-route.h.rej"
    rmdir -- "$stage"
}
trap cleanup EXIT
cp -- "$net/xnu_net.c" "$stage/"
patch -s --batch --forward --fuzz=0 --no-backup-if-mismatch -d "$stage" -p1 < "$d/xnu-net-flow.patch"
route=()
patched=(xnu_net.c)
extra=()
if [[ $# == 3 ]]; then
    wifi="$d/../wifi/xnu-net-route.patch"
    echo "5707c2edea6ec394b476cf9e3f61269a5bccd9c30cb8f040da89d25e85fb2e9b  $wifi" | sha256sum -c -
    cp -- "$net/rec-files.h" "$stage/rec-files-route.h"
    for patchfile in "$wifi" "$d/rec-files-route.patch"; do
        patch -s --batch --forward --fuzz=0 --no-backup-if-mismatch -d "$stage" -p1 < "$patchfile"
    done
    patched+=(rec-files-route.h)
    route=(-DYUDI_WIFI_ROUTE=1)
    extra=("$wifi" "$d/rec-files-route.patch")
fi
(cd "$stage" && sha256sum "${patched[@]}") > "$b/patched.sha256"
opts=("${route[@]}" -DYUDI_REC_RESOLVER -std=gnu11 -O2 -fPIE -pie -fstack-protector-strong
      -Wall -Wextra -Wno-unused-parameter -Werror -Wl,-z,noexecstack,-z,relro,-z,now
      -I"$stage" -I"$d" -I"$s/sys/usr/include" -L"$s/link" -Wl,-rpath-link,"$s/run")
build() {
    nice -n 15 aarch64-linux-gnu-gcc "${opts[@]}" "$1" "$s/run/libslirp.so.0" -o "$b/$2"
    aarch64-linux-gnu-readelf -h "$b/$2" | grep 'Machine:.*AArch64'
    aarch64-linux-gnu-readelf -d "$b/$2" | grep 'NEEDED'
}
build "$stage/xnu_net.c" xnu-net-flow
build "$tests/fox_files_flow.c" flow
bash "$d/build.sh" "$s" "$b/helper"
sha256sum "$net"/{xnu_net.c,rec-files.h} "$d"/{flow.h,owner.h,xnu-net-flow.patch,build-flow.sh,choose.pl,Exchange.command} "${extra[@]}" \
    "$tests"/{fox_files_flow.c,test_fox_file_flow.py,test_fox_file_menu.py,test_fox_file_link.py,test_fox_file_once.py} \
    "$s"/{RUN.sha256,run/libslirp.so.0,sys/usr/include/slirp/libslirp.h} \
    "$b"/{flow,xnu-net-flow,helper/inputs.sha256,patched.sha256} > "$b/inputs.sha256"
