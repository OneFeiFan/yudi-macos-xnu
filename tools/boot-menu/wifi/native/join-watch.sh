#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Read only. Start after checking the sole approved target and before the
# normal menu action. No tapping, association, raw console or SSIDs here.
set -eu
test "$#" = 2
owner=$1
launcher=$2
case "$owner" in ''|*[!0-9]*) exit 2;; esac
case "$launcher" in ''|*[!0-9a-f]*) exit 2;; esac
test "${#launcher}" = 64
r=/data/adb/yudi-macos
kit=kit-$(printf '%.16s' "$launcher")
s="$(cat /proc/sys/kernel/random/boot_id)-$owner"
disk=$(cat "$r/releases/$kit/WORK-DISK")
log=$disk.yudi/visible-ab/zero-diag-recovery-$s.kernel.log
live() {
    test "$(getprop ro.product.device)" = yudi
    test "$(getprop init.svc.recovery)" = running
    grep -Fxq "revision=$kit" "$r/active.conf"
    grep -Fxq "launcher_sha256=$launcher" "$r/.recovery-result"
    grep -Fxq "session=$s" "$r/.recovery-result"
    grep -Fxq "status=presented" "$r/.recovery-result"
    test "$(cat /sys/module/xnu/parameters/disk)" = "$disk"
    test "$(cat /sys/module/xnu/parameters/stop_run)" = 0
    test -f "$log" && test ! -L "$log"
}
live
pos=$(stat -c %s "$log")
inode=$(stat -c %i "$log")
start=$(cut -d' ' -f1 /proc/uptime)
echo "pre_click_uptime=$start"
# Poll only new bytes. Keep a partial last line for the next pass.
for i in $(seq 1 160); do
    sleep .5
    size=$(stat -c %s "$log")
    test "$size" -ge "$pos" && test "$(stat -c %i "$log")" = "$inode" || exit 3
    if test "$size" -gt "$pos"; then
        n=$((size-pos))
        test "$n" -le 2097152 || exit 4
        events=$(tail -c "+$((pos+1))" "$log" | head -c "$n" | LC_ALL=C awk -v start="$start" -v n="$n" '
        function inspect(line) {
            if (!match(line,/^\[ *[0-9]+\.[0-9]+\]/)) return
            t=substr(line,2,RLENGTH-2)+0
            if (t<start) return
            if (match(line,/YudiWifi: (join stage=previous-bsd|join refused|port retired|fault code=5 line=3465 detail=-528335870)|XNU panic:|Kernel panic -/))
                printf "[%.6f] %s\n",t,substr(line,RSTART,RLENGTH)
            else if (line ~ /APPLE80211_IOC_WCL_ASSOCIATE.*res=<FAIL:/)
                printf "[%.6f] APPLE80211_IOC_WCL_ASSOCIATE FAIL:\n",t
            else if (line ~ /APPLE80211_IOC_WCL_BSS_INFO.*res=<GOOD:/)
                printf "[%.6f] APPLE80211_IOC_WCL_BSS_INFO GOOD:\n",t
            else if (line ~ /APPLE80211_IOC_WCL_LEAVE_NETWORK/)
                printf "[%.6f] APPLE80211_IOC_WCL_LEAVE_NETWORK\n",t
        }
        {if(NR>1) {inspect(prev);used+=length(prev)+1} prev=$0}
        END {if (NR && used+length(prev)+1==n) {inspect(prev);used=n} printf "bytes=%d\n", used+0}')
        used=$(printf '%s\n' "$events" | sed -n 's/^bytes=//p')
        pos=$((pos+used))
        printf '%s\n' "$events" | grep '^\[' || :
        case "$events" in
            *'join refused'*|*'ASSOCIATE FAIL:'*|*'LEAVE_NETWORK'*|*'port retired'*|*'panic:'*|*'panic -'*) exit 0;;
        esac
    fi
    if test $((i%10)) = 0; then live; fi
done
echo window_finished=1
