#!/system/bin/sh
# SPDX-License-Identifier: MIT
# One read-only sample in REC. No worker signals, console commands or waits.
set -eu
fail() { echo "REC_EXIT_INCOMPLETE reason=$1" >&2; exit 2; }
case "$#:${1:-}" in
    0:) root=; [ "$(getprop ro.product.device)" = yudi ] &&
        [ "$(getprop init.svc.recovery)" = running ] &&
        [ "$(getprop twrp.user.0.decrypt)" = 1 ] || fail recovery ;;
    2:--fixture) root=$2; [ -n "$root" ] && [ "$root" != / ] || fail fixture ;;
    *) fail usage ;;
esac
p=$root/proc
s=$root/sys
r=$root/data/adb/yudi-native
old=$root/data/adb/yudi-macos
rec=$r/.recovery-result
num() { case "$1" in ''|0*|*[!0-9]*) return 1 ;; esac; }
get() { cat "$1" 2>/dev/null || printf 'NA'; }
boot=$(get "$p/sys/kernel/random/boot_id")
printf '%s\n' "$boot" | grep -Eq '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' || fail boot
before=$(get "$rec")
fields=$(printf '%s\n' "$before" | awk -F= '
    BEGIN {split("format launcher_sha256 session step status reason",names," ")}
    NF!=2 || $1!=names[NR] || $2!~/^[a-zA-Z0-9_-]+$/ {exit 2}
    {print $2}
    END {if(NR!=6)exit 2}') || fail receipt
set -- $fields
[ "$1" = YUDI_REC1 ] && [ "${#2}" = 64 ] || fail format
case "$2" in *[!0-9a-f]*) fail identity ;; esac
sha=$2; session=$3; owner=${session##*-}
num "$owner" && [ "$session" = "$boot-$owner" ] || fail stale
kit=kit-$(printf %.16s "$sha")
release=$r/releases/$kit
active=$(get "$r/active.conf")
[ "$active" = "$(printf 'revision=%s\nlauncher_sha256=%s' "$kit" "$sha")" ] || fail active
disk=$(get "$release/WORK-DISK")
case "$disk" in /data/*) ;; *) fail disk ;; esac
case "$disk" in *'/../'*|*'/./'*|*'//'*) fail disk ;; esac
tag=zero-diag-recovery-$session
b=$root$disk.yudi/visible-ab/$tag
[ "$(get "$b.boot-id")" = "$boot" ] || fail session
read -r now rest <"$p/uptime"
echo "REC_EXIT_V1 session=$session launcher=$sha step=$4 status=$5 reason=$6 uptime=$now"
for m in xnu yudi_gpu yudi_scanout yudi_dma16; do
    d=$s/module/$m
    if [ -d "$d" ]; then
        echo "MODULE $m $(get "$d/initstate") $(get "$d/refcnt")"
    elif [ -d "$s/module/firmware_class" ]; then echo "MODULE $m absent -"
    else fail sysfs; fi
done
x=$s/module/xnu/parameters
if [ -d "$x" ]; then
    echo "GUEST cpus=$(get "$x/cpus") first=$(get "$x/cpu_first") park=$(get "$x/park_secondaries")"
    echo "LOAN $(get "$x/fki_loan_status")"
fi
fw=$(get "$s/module/firmware_class/parameters/path")
case "$fw" in
    NA) fail firmware ;;
    "/data/adb/yudi-native/releases/$kit/firmware") echo FIRMWARE selected ;;
    /data/adb/yudi-native/*|/data/adb/yudi-macos/*) echo FIRMWARE residual ;;
    *) echo FIRMWARE detached ;;
esac
for path in "$root/tmp/yudi-recovery-live" "$r/.upgrade-pending" "$r/.fox-next" \
            "$old/.upgrade-pending" "$old/.fox-next" "$s/kernel/tracing/instances/$tag"; do
    if [ -e "$path" ] || [ -L "$path" ]; then echo "BUSY ${path##*/}"; fi
done
if [ -d "$p/$owner" ]; then echo 'BUSY owner'; fi
awk '/^Mem(Free|Available):/ {print "MEM",$1,$2}' "$p/meminfo"
for name in insmod host bridge watch pool kernel; do
    pid=$(get "$b.$name.pid"); born=$(get "$b.$name.starttime")
    if ! num "$pid" || ! num "$born"; then echo "WORKER $name unknown"; continue; fi
    state=absent
    if [ -d "$p/$pid" ]; then
        current=$(awk '{sub(/^[0-9]+ [(].*[)] /,"");print $20}' "$p/$pid/stat" 2>/dev/null) || fail pid
        num "$current" || fail pid
        if [ "$current" = "$born" ]; then state=present; else state=reused; fi
    fi
    echo "WORKER $name $state $pid $born"
done
awk 'BEGIN {
    for (i=1;i<ARGC;i++) {
        f=ARGV[i]
        if ((getline t < f)>0) {
            name=t; sub(/^[0-9]+ [(]/,"",name); sub(/[)] [^ ].*$/,"",name)
            sub(/^[0-9]+ [(].*[)] /,"",t); split(t,v," ")
            if (v[2]==2 && (name=="xnu-cpu" || name=="xnu-monitor" || name=="xnu-fb")) count++
        }
        close(f)
    }
    print "KTHREADS",count+0
    exit
}' "$p"/[0-9]*/stat
awk '/event=(supervisor_start|worker_start|worker_exit|supervisor_exit) / {print "INS",$0}' "$b.insmod.status" || fail loader
awk -v marker="$tag" '
    /YUDI_STARTUP_CAPTURE_READY / {
        armed=($NF==marker)
        print "CAPTURE",armed+0
        next
    }
    armed && /fki: xnu: (guest halted, run ended|guest requested restart|XNU took a fault|XNU panic:|CPU did not leave XNU|linux64_cpu_entry returned|kernel faults forwarded to XNU|arm_init returned|run ended by stage hook|FKI owned |XNU CPUs |XNU CPU starts on Linux CPU )/ {
        sub(/^.*fki: xnu: /,""); print "KERNEL",$0
    }' "$b.kernel.log" || fail kernel
[ "$before" = "$(get "$rec")" ] && [ "$active" = "$(get "$r/active.conf")" ] &&
    [ "$boot" = "$(get "$p/sys/kernel/random/boot_id")" ] || fail changed
echo REC_EXIT_END
