#!/system/bin/sh
# An optional service for an otherwise unused guest NIC. Never change routing.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
iface=/sys/class/net/xnu0
test -d /sys/module/xnu && test -f "$iface/ifindex"
exec 8>/data/adb/yudi-macos/.guest-net.lock
flock -n 0 <&8
flags=$(cat "$iface/flags")
test "$((flags & 1))" = 0 || { echo 'xnu0 already in use'; exit 1; }
test -z "$(ip -4 addr show dev xnu0 | grep 'inet ' || true)"
idx=$(cat "$iface/ifindex")
cleanup() {
    if test "$(cat "$iface/ifindex" 2>/dev/null)" = "$idx"; then
        ip link set dev xnu0 down
    fi
}
trap cleanup EXIT
ip link set dev xnu0 up
"$here/ld-linux-aarch64.so.1" --library-path "$here" "$here/xnu-net" "$(cat "$here/dns")"
