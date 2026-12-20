#!/system/bin/sh
# An optional service for an otherwise unused guest NIC. Never change routing.
set -eu
# YUDI_AUTO_DNS_V1. Read only connectivity metadata. No IP literals from
# other networks, IPv6 suffixes or resolver fallback from a previous launch.
pick_dns() {
    awk '
    function usable(ip, oct, i) {
        if (split(ip, oct, "[.]") != 4) return 0
        for (i=1; i<=4; i++)
            if (oct[i] !~ /^[0-9]+$/ || length(oct[i])>3 ||
                oct[i]+0>255 || oct[i] ~ /^0[0-9]/) return 0
        return oct[1]>0 && oct[1]!=127 && oct[1]<224 &&
               !(oct[1]==169 && oct[2]==254) &&
               !(oct[1]==192 && oct[2]==168 && oct[3]==77)
    }
    /Active default network:/ {
        sub(/^.*Active default network:[[:space:]]*/, "")
        if ($1 ~ /^[0-9]+$/) active=$1
    }
    /network[{][0-9]+[}]/ && /DnsAddresses:[[:space:]]*\[/ {
        match($0,/network[{][0-9]+[}]/)
        id=substr($0,RSTART+8,RLENGTH-9)
        sub(/^.*DnsAddresses:[[:space:]]*\[/,"")
        if (index($0,"]")==0) next
        sub(/\].*$/,"")
        n=split($0,dns,/[[:space:],]+/)
        for (i=1; i<=n; i++) {
            sub(/^.*\//,"",dns[i])
            if (usable(dns[i])) { if (!(id in found)) found[id]=dns[i]; break }
        }
    }
    END {
        if (!(active in found)) exit 1
        print found[active]
    }'
}
# Offline fixture. Does not access a NIC or the Android service.
if [ "${1:-}" = --pick-dns ]; then pick_dns; exit; fi
here=$(cd "$(dirname "$0")" && pwd)
iface=/sys/class/net/xnu0
test -d /sys/module/xnu && test -f "$iface/ifindex"
exec 8>/data/adb/yudi-macos/.guest-net.lock
flock -n 0 <&8
resolver=$(cat "$here/dns")
if [ "$resolver" = auto ]; then
    resolver=$(dumpsys -t 4 connectivity | pick_dns) || {
        echo 'YUDI_NET_NO_DNS No usable IPv4 DNS on active Android network' >&2
        exit 1
    }
fi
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
"$here/ld-linux-aarch64.so.1" --library-path "$here" "$here/xnu-net" "$resolver"
