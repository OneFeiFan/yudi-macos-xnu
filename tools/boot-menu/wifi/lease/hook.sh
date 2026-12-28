#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Opt-in replacement for the managed station's udhcpc hook, never a
# generic address cleanup script. Everything lives in this REC boot.
set -eu
umask 077
state=/tmp/yudi-wifi
sys=/sys/class/net/wlan0
proc=/proc
test ! -L "$state" && test "$(stat -c '%u:%g:%a' "$state")" = 0:0:700 || exit 2
cd "$state/run"
bb=$PWD/busybox
dnsfile=$state/resolver/resolv.conf
claim=$state/lease.claim
record=$state/lease.record
ready=$state/lease.ready
published=$state/lease
exec 6>"$state/lease.lock"
flock 0 <&6
for f in "$claim" "$record" "$ready" "$published" "$dnsfile" "$state/resolver" "$state/dhcp.pid"; do
    test ! -L "$f" || exit 2
done
uint() { case "$1" in ''|*[!0-9]*|0?*) return 1 ;; esac; test "${#1}" -le 10; }
token() { case "$1" in ''|*[!0-9a-f]*) return 1 ;; esac; test "${#1}" = 32; }
clock() { read -r uptime unused < "$proc/uptime"; now=${uptime%%.*}; uint "$now"; }
starttime() {
    # Read field 22 after removing the process name, which may include spaces.
    statline=$(cat "$proc/$1/stat") || return 1
    printf '%s\n' "${statline##*) }" | "$bb" awk '$1 != "Z" && $20~/^[0-9]+$/ { print $20; found=1 }END{exit !found}'
}
ipv4() {
    case "$1" in ''|*[!0-9.]*) return 1 ;; esac
    printf '%s\n' "$1" | "$bb" awk -F. 'NF!=4 || $1==0 || $1==127 || $1>=224 || ($1==192 && $2==168 && $3==77) {exit 1}
        {for(i=1;i<=4;i++) if ($i!~/^[0-9]+$/ || length($i)>3 || $i+0>255 || $i~/^0[0-9]/) exit 1}'
}
put() { printf '%s\n' "$2" > "$1.new"; mv -f "$1.new" "$1"; }
same_device() {
    test "$(cat "$sys/ifindex")" = "$index" && test "$(cat "$sys/address")" = "$mac"
}
current() {
    test "$(starttime "$pid")" = "$ticks" && same_device &&
    test "$(cat "$sys/carrier")" = 1 || return 1
    # Confirm exactly the profile selected in this session before each ACK.
    assoc=$("$PWD/ld-linux-aarch64.so.1" --library-path "$PWD" "$PWD/wpa_cli" \
             -p "$state/ctrl" -i wlan0 status) || return 1
    for check in wpa_state=COMPLETED key_mgmt=NONE "id=$profile" "bssid=$ap"; do
        printf '%s\n' "$assoc" | grep -Fqx "$check" || return 1
    done
}
owned_addr() {
    "$bb" ip -o -4 addr show dev wlan0 | "$bb" awk -v a="$1" -v t="$label" '
        {ok=tag=0; for(i=1;i<=NF;i++){if($i=="inet" && $(i+1)==a)ok=1; if($i==t)tag=1} if(ok&&tag)n++}
        END{exit n!=1 || NR!=1}'
}
owned_route() {
    "$bb" ip -4 route show default | "$bb" awk -v g="$1" '
        $1=="default" && $2=="via" && $3==g && $4=="dev" && $5=="wlan0" &&
        $6=="metric" && $7==23771 && NF==7 {n++} END{exit n!=1 || NR!=1}'
}
vacant() {
    routes=$("$bb" ip -4 route show default) || return 1
    addrs=$("$bb" ip -o -4 addr show dev wlan0) || return 1
    test -z "$routes$addrs" && test ! -e "$dnsfile" && test ! -e "$published"
}
read_record() {
    read -r owner address gateway resolver inode unused < "$record"
    test "$owner" = "$key" && test -z "$unused" || exit 3
    ipv4 "${address%/*}" && uint "${address#*/}" && ipv4 "$gateway" && ipv4 "$resolver" || exit 3
    test ! -f "$published" || test "$(cat "$published")" = "$address $gateway $resolver" || exit 3
    if test -f "$dnsfile"; then
        test "$(stat -c '%d:%i' "$dnsfile")" = "$inode" &&
        test "$(cat "$dnsfile")" = "nameserver $resolver" || exit 3
    fi
}
drop() {
    # Never delete a replacement station's route or unlabelled address.
    if test ! -f "$record"; then
        test ! -e "$published" && test ! -e "$dnsfile" && test ! -e "$ready" || exit 3
        return
    fi
    read_record
    routes=; addrs=
    if test -d "$sys" && same_device; then
        routes=$("$bb" ip -4 route show default)
        addrs=$("$bb" ip -o -4 addr show dev wlan0)
        if test -n "$addrs"; then owned_addr "$address" || exit 3; fi
        if test -n "$routes"; then
            test -n "$addrs" && owned_route "$gateway" || exit 3
        fi
    fi
    rm -f "$ready" "$dnsfile"
    if test -n "$routes"; then
        "$bb" ip route del default via "$gateway" dev wlan0 metric 23771
    fi
    if test -n "$addrs"; then
        "$bb" ip addr del "$address" dev wlan0
    fi
    rm -f "$published" "$record"
}
if test "$1" = reserve; then
    test "$#" = 5 && token "$2" && uint "$3" && uint "$4" || exit 2
    test ! -e "$claim" && test ! -e "$record" && test ! -e "$ready" && test ! -e "$state/dhcp.pid" || exit 3
    vacant || exit 3
    key=$2; pid=$3; profile=$4; ap=$5
    index=$(cat "$sys/ifindex"); mac=$(cat "$sys/address"); ticks=$(starttime "$pid")
    uint "$index" && test "$pid" = "$PPID" && current || exit 4
    mkdir -p "$state/resolver"
    chmod 0755 "$state/resolver"
    put "$claim" "$key $pid $ticks $index $mac $profile $ap"
    exit 0
fi
if test ! -f "$claim"; then
    # Never adopt old untagged leases. Their original owner is unknown.
    case "$1" in
        recover) test ! -e "$published" && test ! -e "$dnsfile" && test ! -e "$record" &&
                 test ! -e "$ready" && test ! -e "$state/dhcp.pid" || exit 3; exit 0 ;;
        release) exit 0 ;;
        *) exit 3 ;;
    esac
fi
read -r key pid ticks index mac profile ap unused < "$claim"
token "$key" && uint "$pid" && uint "$index" && uint "$profile" && test -z "$unused" || exit 3
label=wlan0:y$(printf %s "$key" | "$bb" tail -c 8)
case "$1" in
    recover)
        # No signal by PID. A live child is exclusively its parent's job.
        live=
        if test -d "$proc/$pid"; then live=$(starttime "$pid") || exit 4; fi
        if test "$live" = "$ticks"; then
            clock
            read -r id expires unused < "$ready"
            test "$key" = "$id" && uint "$expires" && test "$now" -lt "$expires" && current || exit 4
            read_record
            owned_addr "$address" && owned_route "$gateway" && test -f "$dnsfile" && test -f "$published" || exit 4
            exit 0
        fi ;;
    release) test "$2" = "$key" || exit 3 ;;
    bound|renew|deconfig)
        test "$interface" = wlan0 && test "${YUDI_LEASE_KEY:-}" = "$key" &&
        test "$PPID" = "$pid" && test "$(starttime "$pid")" = "$ticks" || exit 3
        if test "$1" = deconfig; then drop; exit 0; fi
        clock
        uint "${lease:-}" && test "$lease" -ge 2 && test "$lease" -le 4294967295 || exit 2
        end=$((now+lease))
        gw=${router%% *}; ns=${dns%% *}
        ipv4 "$ip" && ipv4 "$gw" && ipv4 "$ns" && uint "$mask" &&
        test "$mask" -ge 1 && test "$mask" -le 30 || exit 2
        current || exit 4
        new="$ip/$mask"
        if test -f "$record"; then
            read_record
            if test "$new $gw $ns" = "$address $gateway $resolver" &&
               test -f "$published" && test -f "$dnsfile" &&
               owned_addr "$address" && owned_route "$gw"; then
                put "$ready" "$key $end"; exit 0
            fi
            drop
        fi
        vacant || exit 3
        printf 'nameserver %s\n' "$ns" > "$state/resolver/resolv.new"
        chmod 0644 "$state/resolver/resolv.new"
        inode=$(stat -c '%d:%i' "$state/resolver/resolv.new")
        # Journal first, then publish the deadline only after all side effects succeed.
        put "$record" "$key $new $gw $ns $inode"
        "$bb" ip addr add "$new" dev wlan0 label "$label"
        owned_addr "$new" || exit 3
        "$bb" ip route add default via "$gw" dev wlan0 metric 23771
        owned_route "$gw" && current || exit 3
        put "$published" "$new $gw $ns"
        mv -f "$state/resolver/resolv.new" "$dnsfile"
        put "$ready" "$key $end"
        echo YUDI_WIFI_BOUND
        exit 0 ;;
    *) exit 2 ;;
esac
drop
if test -f "$state/dhcp.pid" && test "$(cat "$state/dhcp.pid")" = "$pid"; then rm -f "$state/dhcp.pid"; fi
rm -f "$claim"
