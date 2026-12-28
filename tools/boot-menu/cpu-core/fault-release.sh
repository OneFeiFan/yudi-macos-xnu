#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Operator recovery for an ALREADY STOPPED hosted guest only. Never emit HALT
# or select a release. Keep the failure receipt and have the owner exit 1.
set -eu
umask 077
die() { echo "REC_DRAIN_REFUSED reason=$1" >&2; exit 2; }
[ "$#" = 5 ] || die arguments
mode=$1; session=$2; digest=$3; snap=$4; proof=$5
case "$mode" in inspect|release-host) ;; *) die mode;; esac
hash() { printf '%s\n' "$1" | grep -Eq '^[0-9a-f]{64}$'; }
number() { case "$1" in ''|0*|*[!0-9]*) return 1;; esac; }
checkhash() { [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ] || die checksum; }
hash "$digest" && hash "$proof" || die digest
r=/data/adb/yudi-macos
m=/sys/module/xnu
live=/tmp/yudi-recovery-live
owner=${session##*-}
boot=$(cat /proc/sys/kernel/random/boot_id)
number "$owner" && [ "$owner" -gt 1 ] && [ "$session" = "$boot-$owner" ] || die session
[ "$(id -u)" = 0 ] && [ "$(getprop ro.product.device)" = yudi ] &&
    [ "$(getprop init.svc.recovery)" = running ] &&
    [ "$(getprop twrp.user.0.decrypt)" = 1 ] || die recovery
checkhash /system/bin/yudi-recovery.sh 3f9e14d51463d1f8aa13e9221022ac278249fc5540ba29f310c512ed71548719
[ "$(readlink -f "$r")" = "$r" ] && [ "$(stat -c '%u:%g:%a' "$r")" = 0:0:700 ] || die runtime
[ -f "$r/.select.lock" ] && [ ! -L "$r/.select.lock" ] || die lock
exec 9>>"$r/.select.lock"
flock -n 0 <&9 || die busy
rev=kit-$(printf %.16s "$digest")
kit=$r/releases/$rev
disk=$(cat "$kit/WORK-DISK")
case "$disk" in /data/*/work.img) ;; *) die disk;; esac
[ "$(readlink -f "$disk")" = "$disk" ] && [ "$(stat -c '%u:%g:%a:%h' "$disk")" = 0:0:600:1 ] || die disk
tag=zero-diag-recovery-$session
b=$disk.yudi/visible-ab/$tag
case "$snap" in /data/local/tmp/*/incident-"$owner") ;; *) die snapshot;; esac
[ "$(readlink -f "$snap")" = "$snap" ] && [ "$(stat -c '%u:%g:%a' "$snap")" = 0:0:700 ] || die snapshot
# proof is the hash of the operator's previously verified snapshot manifest.
checkhash "$snap/SHA256SUMS" "$proof"
[ -f "$snap/work.img" ] && [ "$(readlink -f "$snap/work.img")" = "$snap/work.img" ] &&
    [ "$(stat -c '%u:%g:%a:%h:%s' "$snap/work.img")" = "0:0:600:1:$(stat -c %s "$disk")" ] &&
    [ "$(stat -c '%i' "$snap/work.img")" != "$(stat -c '%i' "$disk")" ] || die copy
cmp -s "$disk.yudi/keystore.bin" "$snap/keystore.bin" &&
    cmp -s "$disk.yudi/yudi-payload.img" "$snap/yudi-payload.img" || die companion
cmp -s "$r/.recovery-result" "$snap/result" && cmp -s "$r/active.conf" "$snap/active.conf" || die stale
[ "$(cat "$b.boot-id")" = "$boot" ] || die boot
pid=$(cat "$b.insmod.pid"); born=$(cat "$b.insmod.starttime")
number "$pid" && number "$born" && [ ! -e "/proc/$pid" ] || die loader
awk -v pid="$pid" -v stamp="$born" -v boot="$boot" '
/event=supervisor_start / { if (++n!=1 || $NF!="boot_id="boot) bad=1 }
/event=worker_start / { if (++n!=2 || $3!="pid="pid || $4!="starttime="stamp) bad=1 }
/event=worker_exit / { if (++n!=3 || $3!="pid="pid || $4!="exit_code=0") bad=1 }
/event=supervisor_exit / { if (++n!=4 || $3!="exit_code=0") bad=1 }
END {exit (bad || n!=4)}' "$b.insmod.status" || die workers
awk -v tag="$tag" '
/YUDI_STARTUP_CAPTURE_READY / { if (++marks!=1 || $NF!=tag) bad=1; next }
marks && /guest halted, run ended|guest requested restart|CPU did not leave XNU|arm_init returned/ {bad=1}
marks && /fki: xnu: XNU panic:/ { if (++n!=1) bad=1 }
marks && /fki: xnu: run stopped by the host \(stop_run\)/ { if (++n!=2) bad=1 }
marks && /fki: xnu: run ended by stage hook/ { if (++n!=3) bad=1 }
END {exit (bad || n!=3)}' "$b.kernel.log" || die cause
guard() {
    [ "$(tr '\000' ' ' <"/proc/$owner/cmdline")" = 'sh /system/bin/yudi-recovery.sh run ' ] &&
        [ -f "$live/stop" ] && [ ! -e "$r/.upgrade-pending" ] && [ ! -e "$r/.fox-next" ] || die owner
    printf 'revision=%s\nlauncher_sha256=%s\n' "$rev" "$digest" | cmp -s - "$r/active.conf" || die active
    printf 'format=YUDI_REC1\nlauncher_sha256=%s\nsession=%s\nstep=monitor\nstatus=failed\nreason=halt-unconfirmed\n' \
        "$digest" "$session" | cmp -s - "$r/.recovery-result" || die receipt
    [ "$(cat "$m/initstate")" = live ] && [ "$(cat "$m/parameters/stop_run")" = 1 ] &&
        [ "$(cat "$m/parameters/disk")" = "$disk" ] &&
        [ "$(cat /sys/module/firmware_class/parameters/path)" = "$kit/firmware" ] &&
        [ "$(stat -c '%i:%s:%Y:%Z:%b' "$disk")" = "$(cat "$snap/disk.identity")" ] || die binding
    grep -Eq '^enabled=1 stopped=1 seq=0 pages=0 owner=0 wait_mask=0 failed=0 ' "$m/parameters/fki_loan_status" || die outstanding
    awk 'BEGIN {
        for(i=1;i<ARGC;i++) {
            if ((getline line < ARGV[i])>0 && line ~ /^[0-9]+ \(xnu-(cpu|monitor|fb)\) [A-Z] 2 /) exit 2
            close(ARGV[i])
        }
        exit 0
    }' /proc/[0-9]*/stat || die threads
}
check_worker() {
    id=$(cat "$b.$1.pid"); start=$(cat "$b.$1.starttime")
    number "$id" && number "$start" && [ "$id" -gt 1 ] || die pid
    [ -d "/proc/$id" ] || return 0
    [ "$(awk '{sub(/^.*\) /,"");print $20}' "/proc/$id/stat")" = "$start" ] &&
        tr '\000' '\n' <"/proc/$id/cmdline" | grep -Fxq "$kit/$2" || die identity
}
guard
check_worker bridge bin/display-bridge
check_worker host bin/xm2v-hostcall
echo REC_DRAIN_INSPECTED
[ "$mode" = release-host ] || exit 0
# TERM uses the same two processes as the regular stop command. No forced
# teardown, no signal to the guest, its owner, or another session.
finish() {
    guard
    check_worker "$1" "$2"
    [ -d "/proc/$id" ] || return 0
    kill -TERM "$id" || die term
    for n in $(seq 1 15); do [ ! -e "/proc/$id" ] && return 0; sleep 1; done
    die pending
}
finish bridge bin/display-bridge
finish host bin/xm2v-hostcall
sync
guard
[ "$(cat "$m/refcnt")" = 0 ] || die referenced
rmmod xnu || die module
# The original owner's failure trap handles the display, tracing and firmware.
for n in $(seq 1 45); do [ ! -e "/proc/$owner" ] && break; sleep 1; done
for node in "/proc/$owner" "$live" "$m" /sys/module/yudi_scanout /sys/module/yudi_dma16; do
    [ ! -e "$node" ] || die residual
done
[ "$(cat /sys/module/firmware_class/parameters/path)" != "$kit/firmware" ] || die firmware
cmp -s "$r/.recovery-result" "$snap/result" && cmp -s "$r/active.conf" "$snap/active.conf" || die history
echo REC_HOST_RELEASED_AFTER_FAULT
