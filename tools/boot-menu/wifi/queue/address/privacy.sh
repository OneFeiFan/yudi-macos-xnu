# SPDX-License-Identifier: MIT
# Only run once after a clean REC radio probe, before wpa_supplicant and
# before OrangeFox can pin a station. The firmware address stays untouched.
yw_private_station() (
    set -eu
    dev=/sys/class/net/wlan0
    test ! -e /tmp/yudi-wifi/wpa.pid && test ! -e /tmp/yudi-wifi/ctrl/wlan0 || exit 1
    test ! -e /tmp/yudi-wifi/allow-once || exit 1
    flags=$(cat "$dev/flags")
    test "$((flags & 1))" = 0 || exit 1
    initial=$(cat "$dev/address")
    raw=$(./busybox od -An -N6 -tx1 /dev/urandom) || exit 1
    set -- $raw
    test "$#" = 6 || exit 1
    for byte do case "$byte" in [0-9a-f][0-9a-f]) ;; *) exit 1 ;; esac; done
    localmac=$(printf '%02x:%s:%s:%s:%s:%s' "$(((0x$1 & 252) | 2))" "$2" "$3" "$4" "$5" "$6")
    test "$initial" != "$localmac" || exit 1
    ./busybox ip link set dev wlan0 address "$localmac" >/dev/null 2>&1 || exit 1
    test "$(cat "$dev/address")" = "$localmac" || exit 1
)
# Preserve discovery if this driver cannot set the address. The station
# declines private-network confirmation over a universal radio address.
if yw_private_station; then
    echo YUDI_WIFI_REC_PRIVATE_READY
else
    echo YUDI_WIFI_REC_PRIVATE_UNAVAILABLE >&2
fi
