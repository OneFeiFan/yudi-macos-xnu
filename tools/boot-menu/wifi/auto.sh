#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Called only by the verified, opted-in REC launcher before its firmware switch.
set -eu
umask 077
test "$(id -u)" = 0
test "$(getprop ro.product.device)" = yudi
test "$(getprop init.svc.recovery)" = running
test "$(getprop twrp.user.0.decrypt)" = 1
test ! -d /sys/module/xnu
test -S /tmp/yudi-recovery-live/display.sock
here=$(cd "$(dirname "$0")" && pwd -P)
state=/tmp/yudi-wifi
if test ! -e "$state"; then
    mkdir -m 700 "$state"
    ln -s "$here" "$state/run"
fi
test ! -L "$state"
test "$(stat -c '%u:%g:%a' "$state")" = 0:0:700
# Leave manually managed stations and other kit revisions alone.
test "$(readlink "$state/run")" = "$here"
cd "$state/run"
if test ! -d /sys/class/net/wlan0; then
    sh radio.sh
else
    test -d /sys/module/qca6490
fi
sh link.sh ready
# Answer DHCP when en0 first comes up, even if the operator takes minutes
# to choose an AP. Early guest traffic is limited to DHCP and ARP by xnu-net.
# No wireless profile or default route is created here.
if test -s "$state/lease" && sh link.sh status | grep -qx 'wpa_state=COMPLETED'; then
    set -- online
elif test ! -e "$state/lease"; then
    set -- standby
else
    echo YUDI_WIFI_STALE_LEASE >&2
    exit 1
fi
nohup setsid sh guest.sh "$1" > "$state/net.log" 2>&1 </dev/null 9>&- &
for i in $(seq 1 30); do
    if grep -qx YUDI_WIFI_ARMED "$state/net.log"; then
        echo YUDI_WIFI_DHCP_ARMED
        exit 0
    fi
    sleep 0.1
done
exit 1
