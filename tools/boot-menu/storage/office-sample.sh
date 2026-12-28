#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Optional: caller has the active REC session lock and has just verified live().
# Run once per sample, never a background worker. No disk contents are opened.
set -efu
export LC_ALL=C
[ "$#" = 2 ] || exit 2
disk=$2
params=/sys/module/xnu/parameters
power=/sys/class/power_supply/battery
owned() {
    [ -f "$disk" ] && [ ! -L "$disk" ] && [ "$(readlink -f "$disk")" = "$disk" ] &&
        [ "$(cat "$params/disk")" = "$disk" ] &&
        [ -f "$params/rec_office" ] && [ ! -L "$params/rec_office" ] &&
        [ -w "$params/rec_office" ]
}
owned || exit 1
case "$1" in
    clear) printf '0\n' > "$params/rec_office"; exit ;;
    sample) ;;
    *) exit 2 ;;
esac
# 0 unavailable, 1 normal/charging, 2 caution, 3 urgent. Never pass disk
# identifiers, raw energy values or file paths to the guest.
clock=$(cat /proc/uptime) || exit 1
status=$(cat "$power/status" 2>/dev/null) || status=
pct=$(cat "$power/capacity" 2>/dev/null) || pct=
again=$(cat "$power/status" 2>/dev/null) || again=
[ "$status" = "$again" ] || status=
case "$status" in Discharging|Charging|Full) ;; *) status= ;; esac
case "$pct" in 0|[1-9]|[1-9][0-9]|100) ;; *) pct= ;; esac
fs=$(stat -f -c '%a %S' "$disk" 2>/dev/null) || fs=
word=$(awk -v clock="$clock" -v fs="$fs" -v state="$status" -v pct="$pct" '
    BEGIN {
        split(clock,t," ")
        if (t[1] !~ /^[0-9]+[.][0-9]+$/ || t[1]+0 < 1 || t[1]+0 >= 134217728) exit 1
        power=space=0
        if (state!="" && pct!="") power=state!="Discharging" ? 1 : pct+0<=5 ? 3 : pct+0<=15 ? 2 : 1
        if (split(fs,f," ")==2 && f[1]~/^[0-9]+$/ && f[2]~/^[0-9]+$/ &&
            f[2]+0>0 && f[1]*f[2]<9007199254740992) {
            bytes=f[1]*f[2]
            space=bytes<=268435456 ? 3 : bytes<=1073741824 ? 2 : 1
        }
        printf "%.0f\n", int(t[1])*16 + space*4 + power
    }') || exit 1
owned || exit 1
printf '%s\n' "$word" > "$params/rec_office"
