#!/system/bin/sh
# SPDX-License-Identifier: MIT
# udhcpc hook for the one REC-only station. No edits to Android DNS files.
set -eu
umask 077
test "$interface" = wlan0
cd /tmp/yudi-wifi/run
state=/tmp/yudi-wifi
bb=$PWD/busybox
ipv4() {
    case "$1" in ''|*[!0-9.]*) return 1 ;; esac
    echo "$1" | "$bb" awk -F. 'NF!=4 || $1==0 || $1==127 || $1>=224 || ($1==192 && $2==168 && $3==77) {exit 1}
        {for(i=1;i<=4;i++) if ($i!~/^[0-9]+$/ || length($i)>3 || $i+0>255 || $i~/^0[0-9]/) exit 1}'
}
# A stable directory in xnu-net's private mount namespace, replace the
# resolver atomically so libslirp sees a new inode on lease changes.
publish_dns() {
    local dir="$state/resolver"
    test ! -L "$dir"
    mkdir -p "$dir"
    chmod 0755 "$dir"
    printf 'nameserver %s\n' "$resolver" > "$dir/resolv.new"
    chmod 0644 "$dir/resolv.new"
    mv -f "$dir/resolv.new" "$dir/resolv.conf"
}
remove_old() {
    local address gateway resolver
    if test -f "$state/lease"; then
        read -r address gateway resolver < "$state/lease"
        "$bb" ip route del default via "$gateway" dev wlan0 metric 23771 2>/dev/null || :
        "$bb" ip addr del "$address" dev wlan0 2>/dev/null || :
        rm -f "$state/lease"
    fi
}
case "$1" in
    deconfig) remove_old; rm -f "$state/resolver/resolv.conf" ;;
    bound|renew)
        gateway=${router%% *}
        resolver=${dns%% *}
        ipv4 "$ip" && ipv4 "$gateway" && ipv4 "$resolver" || exit 2
        case "$mask" in ''|*[!0-9]*) exit 3 ;; esac
        test "$mask" -ge 1 && test "$mask" -le 30 || exit 3
        if test -f "$state/lease" && test "$(cat "$state/lease")" = "$ip/$mask $gateway $resolver"; then publish_dns; exit 0; fi
        remove_old
        "$bb" ip addr add "$ip/$mask" dev wlan0
        if ! "$bb" ip route add default via "$gateway" dev wlan0 metric 23771; then
            "$bb" ip addr del "$ip/$mask" dev wlan0
            exit 4
        fi
        printf '%s %s %s\n' "$ip/$mask" "$gateway" "$resolver" > "$state/lease.new"
        mv "$state/lease.new" "$state/lease"
        publish_dns
        echo YUDI_WIFI_BOUND ;;
esac
