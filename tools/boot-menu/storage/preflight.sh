#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Read-only. The caller must have verified and locked this release first.
# Never open the guest disk or the keystore for reading: use metadata only.
set -efu
export LC_ALL=C
invalid() {
    printf 'YUDI_STORAGE1 status=blocked reason=invalid-state field=%s\n' "$1"
    exit 4
}
ordinary() { [ -f "$1" ] && [ ! -L "$1" ] && [ "$(readlink -f "$1")" = "$1" ]; }
[ "$#" = 2 ] || invalid arguments
image=$1/guest/yudi-payload.img
disk=$2
state=$disk.yudi
copy=$state/yudi-payload.img
key=$state/keystore.bin
ordinary "$disk" || invalid disk
ordinary "$image" && [ -s "$image" ] || invalid payload
target=$disk
if [ -e "$state" ] || [ -L "$state" ]; then
    [ -d "$state" ] && [ "$(readlink -f "$state")" = "$state" ] || invalid directory
    [ "$(stat -c %d "$state")" = "$(stat -c %d "$disk")" ] || invalid filesystem
    target=$state
fi
key_kib=1024
if [ -e "$key" ] || [ -L "$key" ]; then
    ordinary "$key" && [ "$(stat -c '%h:%s' "$key")" = 1:1048576 ] || invalid keystore
    key_kib=0
fi
reuse=0
if [ -e "$copy" ] || [ -L "$copy" ]; then
    ordinary "$copy" || invalid transfer
    if cmp -s "$image" "$copy"; then reuse=1; fi
fi

# Measure the state filesystem, not the virtual APFS capacity. Relative space
# on sparse/compressed images cannot predict future guest writes. Warn only.
fs=$(stat -f -c '%a %S' "$target" 2>/dev/null) || fs=
backing=$(stat -c '%s %b' "$disk" 2>/dev/null) || backing=
payload=$(stat -c %s "$image" 2>/dev/null) || payload=
battery=/sys/class/power_supply/battery
charge=$(cat "$battery/status" 2>/dev/null) || charge=
level=$(cat "$battery/capacity" 2>/dev/null) || level=
second=$(cat "$battery/status" 2>/dev/null) || second=
[ "$charge" = "$second" ] || charge=
case "$charge" in
    Charging|Discharging|Full) ;;
    'Not charging') charge=Not-charging ;;
    *) charge=unknown ;;
esac
case "$level" in 0|[1-9]|[1-9][0-9]|100) ;; *) level=unknown ;; esac

# Recovery uses mksh. Keep byte arithmetic out of its 32-bit expressions.
awk -v fs="$fs" -v backing="$backing" -v payload="$payload" -v key="$key_kib" \
    -v reuse="$reuse" -v power="$charge" -v pct="$level" '
    function valid(x) { return x ~ /^[0-9]+$/ && x+0 < 9007199254740992 }
    BEGIN {
        avail=gap=need="unknown"
        if (split(fs,f," ")==2 && valid(f[1]) && valid(f[2]) && f[2]+0>0 &&
            f[1]*f[2] < 9007199254740992) avail=int(f[1]*f[2]/1024)
        if (split(backing,b," ")==2 && valid(b[1]) && valid(b[2])) {
            hole=b[1]-512*b[2]
            gap=hole>0 ? int((hole+1023)/1024) : 0
        }
        if (reuse) need=key+0
        else if (valid(payload) && payload+0>0) need=int((payload+1023)/1024)+key
        status="ok"; reason="none"; rc=0
        if (avail!="unknown" && need!="unknown" && avail+0<need+0) {
            status="blocked"; reason="insufficient-space"; rc=2
        } else if (power=="Discharging" && pct!="unknown" && pct+0<=5) {
            status="blocked"; reason="critical-battery"; rc=3
        } else if (avail=="unknown" || need=="unknown" || gap=="unknown") {
            status="unknown"; reason="storage-unavailable"
        } else if (avail==need || gap>avail-need) {
            status="warn"; reason="limited-headroom"
        } else if (power=="unknown" || pct=="unknown") {
            status="unknown"; reason="power-unavailable"
        } else if (power=="Discharging" && pct+0<=15) {
            status="warn"; reason="low-battery"
        }
        printf "YUDI_STORAGE1 status=%s reason=%s available_kib=%s required_kib=%s sparse_estimate_kib=%s reuse=%d battery_pct=%s power=%s\n",
            status,reason,avail,need,gap,reuse,pct,power
        exit rc
    }'
