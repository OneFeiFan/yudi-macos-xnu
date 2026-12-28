#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Activate only the existing xnu0 backend, and undo our own change on exit.
set -eu
umask 077
state=/tmp/yudi-wifi
here=$(cd "$(dirname "$0")" && pwd -P)
cd "$state/run"
test "$(getprop ro.product.device)" = yudi
test "$(getprop init.svc.recovery)" = running
exec 8>"$state/guest.lock"
flock -n 0 <&8
case "${1:-online}" in
    standby)
        test ! -e "$state/lease"
        test ! -L "$state/resolver"
        test -z "$(./busybox ip -4 route show default)"
        mkdir -p "$state/resolver"
        chmod 0755 "$state/resolver"
        # Bind the stable directory, never a file which a renewal replaces.
        rm -f "$state/resolver/resolv.conf" ;;
    online)
        read -r address router dns < "$state/lease"
        test "$(cat /sys/class/net/wlan0/carrier)" = 1
        ./busybox ip -4 route show default | grep -Fq "via $router dev wlan0"
        test "$(cat "$state/resolver/resolv.conf")" = "nameserver $dns"
        ;;
    *) exit 2 ;;
esac
echo YUDI_WIFI_ARMED
i=0
while [ ! -d /sys/module/xnu ] || [ ! -f /sys/class/net/xnu0/ifindex ]; do
    i=$((i+1))
    test "$i" -le 240 || exit 2
    sleep 0.5
done
idx=$(cat /sys/class/net/xnu0/ifindex)
test "$(( $(cat /sys/class/net/xnu0/flags) & 1 ))" = 0
test -z "$(./busybox ip -4 addr show dev xnu0 | grep 'inet ' || :)"
cleanup() {
    if test "$(cat /sys/class/net/xnu0/ifindex 2>/dev/null)" = "$idx"; then
        ./busybox ip link set dev xnu0 down
    fi
    echo YUDI_WIFI_GUEST_CLOSED
}
trap cleanup EXIT
./busybox ip link set dev xnu0 up
"$PWD/ld-linux-aarch64.so.1" --library-path "$PWD" "$here/xnu-net" 192.168.77.3 --rec-dns
