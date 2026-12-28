#!/system/bin/sh
# SPDX-License-Identifier: MIT
# The control socket and any selected SSID live only in this boot's ramdisk.
set -eu
umask 077
here=$(cd "$(dirname "$0")" && pwd -P)
cd /tmp/yudi-wifi/run
test "$(getprop ro.product.device)" = yudi
test "$(getprop init.svc.recovery)" = running
test -d /sys/class/net/wlan0
state=/tmp/yudi-wifi
loader=$PWD/ld-linux-aarch64.so.1
cli() { "$loader" --library-path "$PWD" "$PWD/wpa_cli" -p "$state/ctrl" -i wlan0 "$@"; }
# Session-only. The host owner explicitly adds a disabled, pinned profile.
# The guest can later select it, never create it or change its properties.
if [ "$1" = allow-open ] || [ "$1" = select-open ]; then
    test "$#" = 3 || exit 2
    test "$(stat -c '%u:%g:%a' "$state")" = 0:0:700 && test ! -L "$state" || exit 2
    exec 7>"$state/selection.lock"
    flock -n 0 <&7
    ap=$2
    hex=$3
    case "$hex" in ''|*[!0-9a-f]*) exit 2 ;; esac
    test "${#hex}" -le 64 && test "$(( ${#hex} % 2 ))" = 0 || exit 2
    test "${#ap}" = 17 && test "$ap" != 00:00:00:00:00:00 || exit 2
    printf '%s\n' "$ap" | grep -Eq '^[0-9a-f][02468ace](:[0-9a-f]{2}){5}$'
    cli scan_results | ./busybox awk -F '\t' -v a="$ap" '$1==a && $4=="[ESS]"{n++} END{exit n!=1}'
    matches() {
        test "$(cli get_network "$1" id_str)" = '"yudi-optin"' &&
        test "$(cli get_network "$1" key_mgmt)" = NONE &&
        test "$(cli get_network "$1" bssid)" = "$ap" || return 1
        raw=$(cli get_network "$1" ssid)
        case "$raw" in
            \"*\") raw=${raw#\"}; raw=${raw%\"}
                   raw=$(printf %s "$raw" | ./busybox hexdump -ve '1/1 "%02x"') ;;
        esac
        test "$raw" = "$hex"
    }
    id=
    for entry in $(cli list_networks | ./busybox awk -F '\t' '$1~/^[0-9]+$/ {print $1}'); do
        if matches "$entry"; then
            test -z "$id" || exit 3
            id=$entry
        fi
    done
    if [ "$1" = allow-open ]; then
        if [ -z "$id" ]; then
            id=$(cli add_network)
            case "$id" in ''|*[!0-9]*) exit 4 ;; esac
            trap 'cli remove_network "$id" >/dev/null || :' EXIT
            cli set_network "$id" ssid "$hex" | grep -qx OK
            cli set_network "$id" bssid "$ap" | grep -qx OK
            cli set_network "$id" key_mgmt NONE | grep -qx OK
            cli set_network "$id" id_str '"yudi-optin"' | grep -qx OK
            matches "$id"
            trap - EXIT
        fi
        echo YUDI_WIFI_ALLOWED
        exit 0
    fi
    test -n "$id" && test ! -f "$state/dhcp.pid" || exit 5
    # No takeover of an independently configured default route.
    routes=$(./busybox ip -4 route show default)
    if test -n "$routes"; then
        read -r prev gw unused < "$state/lease"
        test "$(printf '%s\n' "$routes" | wc -l)" -eq 1
        printf '%s\n' "$routes" | grep -Fq "via $gw dev wlan0"
        printf '%s\n' "$routes" | grep -Fq 'metric 23771'
    fi
    associated() {
        st=$(cli status)
        printf '%s\n' "$st" | grep -qx wpa_state=COMPLETED &&
        printf '%s\n' "$st" | grep -qx "id=$id" &&
        printf '%s\n' "$st" | grep -qx 'key_mgmt=NONE' &&
        printf '%s\n' "$st" | grep -qx "bssid=$ap"
    }
    if ! associated; then
        cli select_network "$id" | grep -qx OK
        for i in $(seq 1 24); do associated && break; sleep 0.5; done
        associated || exit 6
    fi
    ./busybox udhcpc -i wlan0 -n -q -t 3 -T 3 -p "$state/dhcp.pid" \
        -s "$here/lease.sh" >"$state/dhcp.log" 2>&1 7>&-
    associated || exit 7
    read -r address router dns < "$state/lease"
    test "$(cat "$state/resolver/resolv.conf")" = "nameserver $dns"
    ./busybox ip route show default | grep -Fq "via $router dev wlan0"
    if flock -n 0 8>"$state/guest.lock" <&8; then
        nohup setsid sh "$here/guest.sh" >"$state/net.log" 2>&1 </dev/null 7>&- 9>&- &
    fi
    for i in $(seq 1 15); do
        if test -f /sys/class/net/xnu0/flags && test "$(( $(cat /sys/class/net/xnu0/flags) & 1 ))" = 1 &&
                ! flock -n 0 8>"$state/guest.lock" <&8; then
            echo YUDI_WIFI_SELECTED
            exit 0
        fi
        sleep 0.2
    done
    exit 8
fi
case "$1" in
    status) cli status | grep -E '^(wpa_state|key_mgmt|freq|ip_address)='; exit ;;
    stop) cli terminate; exit ;;
    scan) cli scan | grep -x OK; exit ;;
    results) cli scan_results; exit ;;
    ready) test "$#" = 1 ;;
    join-open) test "$#" = 2 ;;
    *) exit 2 ;;
esac
if test ! -S "$state/ctrl/wlan0"; then
    test ! -e "$state/ctrl/wlan0"
    test -z "$(./busybox ip -4 route show default)"
    mkdir -p "$state/ctrl"
    printf 'ctrl_interface=%s/ctrl\n' "$state" > "$state/wpa.conf"
    "$loader" --library-path "$PWD" "$PWD/wpa_supplicant" -i wlan0 -D nl80211 -c "$state/wpa.conf" -P "$state/wpa.pid" -B >"$state/wpa.log" 2>&1 </dev/null 9>&-
fi
cli ping | grep -qx PONG
if test "$1" = ready; then echo YUDI_WIFI_CONTROL_READY; exit 0; fi
# Explicit one-boot test only. Never take over another route.
test -z "$(./busybox ip -4 route show default)"
hex=$(printf %s "$2" | ./busybox hexdump -ve '1/1 "%02x"')
test "${#hex}" -ge 2 && test "${#hex}" -le 64 || exit 2
cat > "$state/new.conf" <<EOF
ctrl_interface=$state/ctrl
network={
 ssid=$hex
 key_mgmt=NONE
}
EOF
mv "$state/new.conf" "$state/wpa.conf"
cli reconfigure | grep -qx OK
for n in $(seq 1 25); do
    if cli status | grep -q '^wpa_state=COMPLETED$'; then echo YUDI_WIFI_ASSOCIATED; exit 0; fi
    sleep 1
done
echo YUDI_WIFI_ASSOCIATION_PENDING >&2
exit 1
