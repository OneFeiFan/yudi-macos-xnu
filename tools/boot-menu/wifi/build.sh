#!/bin/bash
# SPDX-License-Identifier: MIT
# Linux cross-build. Input kit supplies the exact libc/loader and user-mode NAT.
set -euo pipefail
export LC_ALL=C
umask 077
here=$(cd "$(dirname "$0")" && pwd)
# The installer job consumes the ARM runner's network artifact directly.
# Local zip builds retain their original pinned network check.
from_run=0
if [[ ${1:-} == --same-run-network ]]; then
    [[ ${YUDI_REC_SCAN:-0} == 1 ]] || exit 2
    from_run=1
    shift
fi
test $# = 2 || { echo 'usage: build.sh KIT.zip BUILD_DIR | build.sh --same-run-network NETWORK_DIR BUILD_DIR' >&2; exit 1; }
kit=$(realpath -e "$1")
if ((from_run)); then
    test -d "$kit"
    (cd "$kit" && sha256sum --strict --quiet -c REC-NETWORK.sha256)
fi
# Never silently inherit a previous source tree or an extra executable.
mkdir -p "$2"
for dir in wpa sys network link run licenses; do
    [[ ! -e "$2/$dir" && ! -L "$2/$dir" ]] || { echo 'Choose a new build directory' >&2; exit 1; }
done
cd "$2"
root=$PWD
mkdir -p deps sys
while read -r sha path; do
    file=deps/${path##*/}
    if [[ ! -e $file ]]; then
        for origin in https://ports.ubuntu.com/ubuntu-ports https://mirrors.ustc.edu.cn/ubuntu-ports https://mirrors.tuna.tsinghua.edu.cn/ubuntu-ports; do
            if curl -fsSL --max-time 80 "$origin/$path" -o "$file.part" && echo "$sha  $file.part" | sha256sum -c --quiet -; then
                mv "$file.part" "$file"; break
            fi
        done
    fi
    echo "$sha  $file" | sha256sum --quiet -c -
    if [[ $file == *.deb ]]; then dpkg-deb -x "$file" sys; fi
done < "$here/ubuntu-arm64.sha256"
# The .dsc, tarball and Ubuntu patches are pinned to signed archive indexes.
dpkg-source --no-check -x deps/wpa_*.dsc wpa
cp "$here/wpa.config" wpa/wpa_supplicant/.config
case "${YUDI_REC_SCAN:-0}" in
    0) ;;
    1)
        patch -s --batch --forward --fuzz=0 -d wpa/wpa_supplicant -p1 < "$here/scan-station.patch"
        mkdir wpa/wpa_supplicant/yudi
        cp "$here"/{scan.c,scan.h,scan-abi.h,scan-run.inc} wpa/wpa_supplicant/yudi/
        ;;
    *) echo 'Unknown YUDI_REC_SCAN option' >&2; exit 2 ;;
esac
if ((from_run)); then
    cp -R "$kit" network
    (cd network && sha256sum --strict --quiet -c REC-NETWORK.sha256)
else
    unzip -oq "$kit" 'network/*' 'SHA256SUMS'
    (cd network && sha256sum --quiet -c "$here/kit-network.sha256")
fi
lib="$root/sys/usr/lib/aarch64-linux-gnu"
mkdir -p link
printf 'GROUP ( %s %s AS_NEEDED ( %s ) )\n' "$root/network/libc.so.6" "$(aarch64-linux-gnu-gcc -print-file-name=libc_nonshared.a)" "$root/network/ld-linux-aarch64.so.1" > link/libc.so.new
mv -f link/libc.so.new link/libc.so
ln -sfn ../network/libm.so.6 link/libm.so
export PKG_CONFIG_LIBDIR="$lib/pkgconfig" PKG_CONFIG_SYSROOT_DIR="$root/sys"
export CFLAGS="-O2 -fPIE -fstack-protector-strong -D_FORTIFY_SOURCE=2 -I$root/sys/usr/include/aarch64-linux-gnu -I$root/sys/usr/include -I$root/sys/usr/include/libnl3"
export LDFLAGS="-L$root/link -Wl,-rpath-link,$root/network -L$lib -Wl,-rpath-link,$lib -Wl,-z,now,-z,relro -pie"
jobs=${YUDI_WIFI_JOBS:-6}
[[ $jobs =~ ^[1-9][0-9]*$ ]] || { echo 'invalid YUDI_WIFI_JOBS' >&2; exit 2; }
make -j"$jobs" -C wpa/wpa_supplicant CC=aarch64-linux-gnu-gcc wpa_supplicant wpa_cli
out=$root/run
mkdir -p "$out" licenses
for name in ld-linux-aarch64.so.1 libc.so.6 libm.so.6 libslirp.so.0 libglib-2.0.so.0 libpcre2-8.so.0; do
    install -m 0755 "network/$name" "$out/$name"
done
# Only REC gets the opt-in resolver namespace. Keep Android's kit untouched.
aarch64-linux-gnu-gcc $CFLAGS -DYUDI_REC_RESOLVER -Wall -Werror -Wno-unused-parameter \
    "$here/../../installer/network/xnu_net.c" -o "$out/xnu-net" $LDFLAGS "$root/network/libslirp.so.0"
aarch64-linux-gnu-strip --strip-unneeded "$out/xnu-net"
chmod 0755 "$out/xnu-net"
for name in libnl-3.so.200 libnl-genl-3.so.200 libcrypto.so.3; do
    install -m 0755 "$lib/$name" "$out/$name"
done
install -m 0755 sys/usr/bin/busybox "$out/"
for name in wpa_cli wpa_supplicant; do
    aarch64-linux-gnu-strip --strip-unneeded "wpa/wpa_supplicant/$name" -o "$out/$name"
    chmod 0755 "$out/$name"
done
cp wpa/COPYING licenses/wpa
cp network/licenses/* licenses/
for pkg in busybox-static libnl-3-200 libnl-genl-3-200 libssl3t64; do
    cp -L "sys/usr/share/doc/$pkg/copyright" "licenses/$pkg"
done
for f in "$out"/*; do
    if [[ $(head -c 4 "$f") == $'\x7fELF' ]]; then
        readelf -h "$f" | grep -q 'Machine:.*AArch64'
        for libname in $(readelf -d "$f" | sed -n 's/^.*NEEDED.*\[\(.*\)\].*/\1/p'); do
            test -f "$out/$libname" || { echo "Missing $libname for $f"; exit 2; }
        done
    fi
done
for f in auto.sh guest.sh radio.sh link.sh lease.sh; do
    sh -n "$here/$f"
    install -m 0700 "$here/$f" "$out/$f"
done
(cd run && sha256sum * > ../RUN.sha256)
printf 'YUDI_REC_WIFI_KIT %s\n' "$out"
