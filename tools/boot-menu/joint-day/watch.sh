#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Stream only boot state and memory data to a private host log over ADB.
# Run as sh -s via adb shell after the REC launch gesture. No persistent writes.
set -eu
r=/data/adb/yudi-macos
report=$r/.recovery-result
read_key() { sed -n "s/^$1=//p" "$report"; }
boot=$(cat /proc/sys/kernel/random/boot_id)
session=$(read_key session)
case "$session" in "$boot"-[0-9]*) ;; *) exit 1 ;; esac
case "$session" in *[!a-f0-9-]*) exit 1 ;; esac
rev=$(sed -n 's/^revision=kit-//p' "$r/active.conf")
case "$rev" in *[!a-f0-9]*) exit 1 ;; esac
test "${#rev}" = 16
kit=$r/releases/kit-$rev
test "$(read_key launcher_sha256)" = "$(sha256sum "$kit/start.sh"|cut -d' ' -f1)"
base=$(cat "$kit/WORK-DISK").yudi/visible-ab/zero-diag-recovery-$session
echo "WATCH $session $rev"
i=0
while [ "$i" -lt 210 ]; do
    grep -qx "session=$session" "$report" || exit 1
    printf 'STATE %s ' "$(cut -d' ' -f1 /proc/uptime)"
    awk -F= '/^(step|status|reason)=/{printf "%s ",$0}' "$report"
    awk '/^(MemFree|MemAvailable|CmaFree|Cached|SReclaimable|SUnreclaim|AnonPages|Dirty|Writeback|Active\(file\)|Inactive\(file\)):/ {printf "%s%s ",$1,$2} END{print ""}' /proc/meminfo
    printf 'VM '
    awk '/^(pgscan_kswapd|pgscan_direct|pgsteal_kswapd|pgsteal_direct|pgsteal_file|oom_kill) / {printf "%s:%s ",$1,$2}' /proc/vmstat
    for node in /proc/sys/vm/clean_min_ratio /sys/class/kgsl/kgsl/page_alloc /sys/class/kgsl/kgsl/page_alloc_max /sys/kernel/dma_heap/total_pools_kb; do
        if [ -r "$node" ] && count=$(cat "$node"); then printf '%s:%s ' "${node##*/}" "$count"; fi
    done
    echo
    if [ "$i" -lt 15 ] || [ "$((i%5))" = 0 ]; then
        if [ -f "$base.boot.log" ]; then
            grep -E '^(FKI_|BOOT_INSMOD|BOOT_PRECONDITION_FAILED)' "$base.boot.log" |tail -6 |cut -c1-224
        fi
        for file in "$base.native.log" "$base.bridge.log" "$base.memory.log"; do
            if [ -f "$file" ]; then tail -2 "$file" |cut -c1-220; fi
        done
        if [ -e /sys/module/xnu/parameters/ram_mb ]; then
            for p in ram_mb host_guard_mb cpus; do
                f=/sys/module/xnu/parameters/$p
                if [ -r "$f" ]; then printf '%s=%s ' "$p" "$(cat "$f")"; fi
            done
            echo
        fi
    fi
    case "$(read_key status)" in failed|stopped|error) break ;; esac
    i=$((i+1))
    sleep 1
done
