#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Operator-only early boot recovery for the B13 bank_init panic. No guest
# filesystem mounted. Never handle a desktop, a time-out or a shutdown panic.
set -eu
umask 077
die() { echo "LEDGER_EXIT_REFUSED $1" >&2; exit 2; }
[ "$#" = 3 ] || die arguments
action=$1
owner=$2
proof=$3
case "$action" in capture|request|inspect|release-host) ;; *) die action;; esac
number() { case "$1" in ''|0*|*[!0-9]*) return 1;; esac; }
number "$owner" && [ "$owner" -gt 1 ] || die owner
r=/data/adb/yudi-macos
digest=25be29c52e6289bf5ca001177f2162258013af0c01b3e0ef367b3818531267e5
revision=kit-25be29c52e6289bf
kit=$r/releases/$revision
m=/sys/module/xnu
live=/tmp/yudi-recovery-live
boot=$(cat /proc/sys/kernel/random/boot_id)
session=$boot-$owner
tag=zero-diag-recovery-$session
[ "$(id -u)" = 0 ] && [ "$(getprop ro.product.device)" = yudi ] &&
    [ "$(getprop init.svc.recovery)" = running ] && [ "$(getprop twrp.user.0.decrypt)" = 1 ] &&
    [ "$(getprop ro.boot.slot_suffix)" = _a ] || die recovery
checkhash() { [ "$(sha256sum "$1" | cut -d' ' -f1)" = "$2" ] || die checksum; }
checkhash /system/bin/yudi-recovery.sh 9e8e2654d2d64ea1b58f69047c262cbe2113f5787a3a49fea15bd38412fc8d04
checkhash /system/bin/yudi-stop.sh a2c97cc3bf35a7a416a571f14b69bab12930be37ccbf55245f462f14023fb052
checkhash /sys/kernel/notes 703247631b40f38c0b24b02205d59e87ccf91525b0fc2899a33dbe8d43beaa01
[ "$(readlink -f "$r")" = "$r" ] && [ "$(stat -c '%u:%g:%a' "$r")" = 0:0:700 ] || die runtime
[ -f "$r/.select.lock" ] && [ ! -L "$r/.select.lock" ] || die lock
exec 9<"$r/.select.lock"
flock -n 0 <&9 || die busy
checkhash "$kit/start.sh" "$digest"
checkhash "$kit/firmware/kc.bin" 136c0da29976abb658c9b767ce76ec4db15c26e60a5b9bc075eaa409d0922bd0
checkhash "$kit/modules/xnu.ko" 3ab8422090369507822f1243417ac579875ee8fd2d2aa81b3caa3ef05b07718e
disk=$(cat "$kit/WORK-DISK")
case "$disk" in /data/*/work.img) ;; *) die disk;; esac
[ "$(readlink -f "$disk")" = "$disk" ] && [ "$(stat -c '%u:%g:%a:%h:%s' "$disk")" = 0:0:600:1:50000000000 ] || die disk
b=$disk.yudi/visible-ab/$tag
[ "$(cat "$b.boot-id")" = "$boot" ] || die boot
grep -Fxq 'YUDI_FIT_PAIR_OK slot=_a kernel=d8e7b436b46c6ff9431ad659a8381da7a6d2c6a7 boot=691f9d1764982f96 module=3ab8422090369507' "$b.boot.log" || die fit
pid=$(cat "$b.insmod.pid")
sup=$(cat "$b.insmod.supervisor.pid")
born=$(cat "$b.insmod.starttime")
number "$pid" && number "$sup" && number "$born" || die loader
awk -v pid="$pid" -v sup="$sup" -v stamp="$born" -v boot="$boot" '
/event=supervisor_start / { if (++n!=1 || $3!="pid="sup || $NF!="boot_id="boot) bad=1 }
/event=worker_start / { if (++n!=2 || $3!="pid="pid || $4!="starttime="stamp) bad=1 }
/event=worker_exit / { if (++n!=3 || $3!="pid="pid || $4!="exit_code=0") bad=1 }
/event=supervisor_exit / { if (++n!=4 || NF!=3 || $3!="exit_code=0") bad=1 }
END {exit (bad || n!=4)}' "$b.insmod.status" || die workers
identity() { stat -c '%i:%s:%Y:%Z:%b' "$disk"; }
original=$(identity)
# Bound to a failure before user space or root mounting. No disk writes,
# key material, full-disk reads or second full-size copy for this path.
start=$(stat -c %Y "$b.insmod.pid")
[ "$(stat -c %Y "$disk")" -lt "$start" ] && [ "$(stat -c %Z "$disk")" -lt "$start" ] || die disk_changed
stamp() { awk '{sub(/^.*\) /,"");print $20}' "/proc/$1/stat"; }
controller=$(stamp "$owner")
number "$controller" || die controller
fingerprint() {
    printf '%s\n' "$session" "$controller" "$original" "$start"
    sha256sum "$b.boot.log" "$b.insmod.status" "$b.insmod.pid" "$b.insmod.starttime" "$b.insmod.supervisor.pid" \
        "$b.bridge.pid" "$b.bridge.starttime" "$b.host.pid" "$b.host.starttime" "$r/active.conf" "$r/selection-$revision/before.conf"
}
evidence=$(fingerprint | sha256sum | cut -d' ' -f1)
case "$action" in capture) [ "$proof" = - ] || die arguments;; *) [ "$evidence" = "$proof" ] || die proof;; esac
receipt() {
    printf 'format=YUDI_REC1\nlauncher_sha256=%s\nsession=%s\nstep=monitor\nstatus=%s\nreason=%s\n' \
        "$digest" "$session" "$1" "$2" | cmp -s - "$r/.recovery-result"
}
guard() {
    [ "$(identity)" = "$original" ] && [ "$(stamp "$owner")" = "$controller" ] &&
        [ "$(tr '\000' ' ' <"/proc/$owner/cmdline")" = 'sh /system/bin/yudi-recovery.sh run ' ] &&
        [ ! -e "/proc/$pid" ] && [ ! -e "/proc/$sup" ] &&
        [ "$(stat -c '%u:%g:%a' "$live")" = 0:0:700 ] && [ ! -L "$live" ] &&
        [ ! -e "$r/.upgrade-pending" ] && [ ! -e "$r/.fox-next" ] || die binding
    printf 'revision=%s\nlauncher_sha256=%s\n' "$revision" "$digest" | cmp -s - "$r/active.conf" || die selected
    [ "$(fingerprint | sha256sum | cut -d' ' -f1)" = "$evidence" ] || die changed
    [ "$(cat "$m/initstate")" = live ] && [ "$(cat "$m/parameters/stop_run")" = 1 ] &&
        [ "$(cat "$m/parameters/disk")" = "$disk" ] &&
        [ "$(cat /sys/module/firmware_class/parameters/path)" = "$kit/firmware" ] || die module
    grep -Fxq 'enabled=1 stopped=1 seq=0 pages=0 owner=0 wait_mask=0 failed=0 grants=0 bytes=0 begins=0 sync_fd=0 completed=0 returned=0' "$m/parameters/fki_loan_status" || die loans
    [ -f "$b.shared.log" ] && [ ! -s "$b.shared.log" ] || die desktop
    awk -v tag="$tag" '
    /YUDI_STARTUP_CAPTURE_READY / { if (++marks!=1 || $NF!=tag) bad=1; next }
    marks && /guest halted, run ended|guest requested restart|CPU did not leave XNU|arm_init returned|mountroot|BSD root:|vfs_mount|apfs_mount|launchd|initproc/ {bad=1}
    marks && /fki: xnu: XNU panic:/ { if (++n!=1) bad=1 }
    marks && /Unable to find entry .cpu_time. in 0xfffffff00782d668 @ledger.c:484/ { if (++n!=2) bad=1 }
    marks && /panic caller 0xfffffff009de1a54/ { if (++n!=3) bad=1 }
    marks && /frame 0xfffffff00a732ac4/ { if (++n!=4) bad=1 }
    marks && /fki: xnu: run ended by stage hook, r = 0x0000000000000001/ { if (++n!=5) bad=1 }
    END {exit (bad || n!=5)}' "$b.kernel.log" || die cause
    awk 'BEGIN { for(i=1;i<ARGC;i++){
        if ((getline line < ARGV[i])>0 && line ~ /^[0-9]+ \(xnu-(cpu|monitor|fb)\) [A-Z] 2 /) exit 2
        close(ARGV[i]) } exit 0 }' /proc/[0-9]*/stat || die threads
    case "$action" in
        capture|request) receipt running none && [ ! -e "$live/stop" ] && [ ! -L "$live/stop" ] || die initial;;
        *) receipt failed halt-unconfirmed && [ -f "$live/stop" ] && [ ! -L "$live/stop" ] || die receipt;;
    esac
}
worker() {
    id=$(cat "$b.$1.pid")
    starttime=$(cat "$b.$1.starttime")
    number "$id" && number "$starttime" && [ "$id" -gt 1 ] || die worker
    [ -d "/proc/$id" ] || return 0
    [ "$(stamp "$id")" = "$starttime" ] &&
        tr '\000' '\n' <"/proc/$id/cmdline" | grep -Fxq "$kit/$2" || die identity
}
guard
worker bridge bin/display-bridge
worker host bin/xm2v-hostcall
echo "LEDGER_EXIT_VERIFIED proof=$evidence"
case "$action" in
    capture|inspect) exit 0;;
    request)
        set -C
        : > "$live/stop"
        echo "STOP_REQUESTED"
        for i in $(seq 1 20); do
            if receipt failed halt-unconfirmed; then echo "FAULT_RECEIPT_PRESERVED"; exit 0; fi
            sleep 1
        done
        die pending;;
esac
finish() {
    guard
    worker "$1" "$2"
    [ -d "/proc/$id" ] || return 0
    kill -TERM "$id" || die term
    for i in $(seq 1 15); do [ ! -d "/proc/$id" ] && return 0; sleep 1; done
    die pending
}
finish bridge bin/display-bridge
finish host bin/xm2v-hostcall
sync
guard
[ "$(cat "$m/refcnt")" = 0 ] || die referenced
rmmod xnu || die unload
for i in $(seq 1 45); do [ ! -e "/proc/$owner" ] && break; sleep 1; done
for node in "/proc/$owner" "$live" "$m" /sys/module/yudi_scanout /sys/module/yudi_dma16; do
    [ ! -e "$node" ] || die residual
done
[ "$(identity)" = "$original" ] && [ "$(cat /sys/module/firmware_class/parameters/path)" != "$kit/firmware" ] || die released
receipt failed halt-unconfirmed || die history
echo LEDGER_HOST_RELEASED
