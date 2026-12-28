#!/bin/bash
# SPDX-License-Identifier: MIT
# Explicit per-boot test in OrangeFox, before swiping to start macOS.
set -euo pipefail
export LC_ALL=C
umask 077
[[ $# == 4 && $3 == --open-test && -n $1 && -n $4 ]] || {
    echo 'usage: stage.sh SERIAL BUILD_DIR --open-test SSID' >&2; exit 2; }
device=("${ADB:-adb}" -s "$1")
base=$(realpath -e "$2")
test -d "$base/run"
(cd "$base/run" && sha256sum --check --strict --quiet ../RUN.sha256)
cmp <(cd "$base/run" && LC_ALL=C ls -1A | LC_ALL=C sort) <(cut -c67- "$base/RUN.sha256" | LC_ALL=C sort)
# SSID travels as data only. Do not interpolate a string into a device shell.
ssid=$(printf '%s' "$4" | base64 -w0)
test "$(printf %s "$4" | wc -c)" -le 32
shell() { "${device[@]}" shell "$1" </dev/null; }
shell 'set -eu
test "$(getprop ro.product.device)" = yudi
test "$(getprop init.svc.recovery)" = running
test "$(getprop twrp.user.0.decrypt)" = 1
test ! -e /sys/module/xnu
test ! -e /sys/class/net/wlan0
test "$(sha256sum /system/bin/recovery | cut -d" " -f1)" = c91024d45d4401b311bbd6706f88861a8b43fc88faa7c32cd042a00d380a1528
test "$(cat /sys/module/firmware_class/parameters/path)" = /lib/firmware
mkdir -m 700 /tmp/yudi-wifi'
for name in run RUN.sha256; do
    path="$base/$name"
    if [[ ${device[0]} == *.exe ]]; then path=$(wslpath -w "$path"); fi
    "${device[@]}" push "$path" /tmp/yudi-wifi/
done
shell 'set -eu
cd /tmp/yudi-wifi/run
sha256sum -c ../RUN.sha256 >/dev/null
chmod 700 . ./*
./ld-linux-aarch64.so.1 --library-path . ./wpa_supplicant -v
./ld-linux-aarch64.so.1 --library-path . --list ./xnu-net >/dev/null
sh radio.sh'
shell "cd /tmp/yudi-wifi/run && sh link.sh join-open \"\$(printf %s $ssid | ./busybox base64 -d)\""
shell 'set -eu
cd /tmp/yudi-wifi/run
./busybox udhcpc -i wlan0 -n -t 4 -T 3 -p /tmp/yudi-wifi/dhcp.pid -s "$PWD/lease.sh" > ../dhcp.log 2>&1
test -s ../lease
nohup setsid sh guest.sh > ../net.log 2>&1 </dev/null &
sleep 1
grep -F YUDI_WIFI_ARMED ../net.log'
echo 'Start macOS from the OrangeFox menu within 120 seconds.'
