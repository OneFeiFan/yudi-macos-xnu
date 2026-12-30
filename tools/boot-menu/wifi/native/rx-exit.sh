#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Operator-only release for 26B123 B13 ed4b68f1, after its RX completion
# panic. No stop, receipt generation, disk mutation, selection or reboot.
set -eu
die() { echo "RX_EXIT_REFUSED $1" >&2; exit 2; }
[ "$#" = 4 ] || die arguments
mode=$1; owner=$2; record=$3; proof=$4
case "$mode" in inspect|release-host) ;; *) die mode;; esac
number() { case "$1" in ''|0*|*[!0-9]*) die number;; esac; }
number "$owner"
[ "$owner" -gt 1 ] || die owner
sum() { sha256sum "$1" | cut -d' ' -f1; }
match() { [ -f "$1" ] && [ ! -L "$1" ] && [ "$(sum "$1")" = "$2" ] || die checksum; }
stamp() { awk '{sub(/^.*\) /,"");print $20}' "/proc/$1/stat"; }
identity() { stat -c '%i:%s:%Y:%Z:%b' "$1"; }
private() { [ "$(readlink -f "$1")" = "$1" ] && [ "$(stat -c '%u:%g:%a' "$1")" = 0:0:700 ] || die directory; }
[ "$(id -u)" = 0 ] && [ "$(getprop ro.product.device)" = yudi ] &&
    [ "$(getprop init.svc.recovery)" = running ] && [ "$(getprop twrp.user.0.decrypt)" = 1 ] &&
    [ "$(getprop ro.boot.slot_suffix)" = _a ] && [ "$(cat /sys/class/power_supply/usb/online)" = 1 ] || die recovery
r=/data/adb/yudi-macos
m=/sys/module/xnu
live=/tmp/yudi-recovery-live
digest=ed4b68f102a773a6b95723faf836d470f04e04898b2a464087fc4f1992c67a5a
rev=kit-ed4b68f102a773a6
kit=$r/releases/$rev
boot=$(cat /proc/sys/kernel/random/boot_id)
session=$boot-$owner
tag=zero-diag-recovery-$session
private "$r"
[ -f "$r/.select.lock" ] && [ ! -L "$r/.select.lock" ] || die lock
exec 9<"$r/.select.lock"
flock -n 0 <&9 || die busy
match /system/bin/yudi-recovery.sh 9e8e2654d2d64ea1b58f69047c262cbe2113f5787a3a49fea15bd38412fc8d04
match /system/bin/yudi-stop.sh a2c97cc3bf35a7a416a571f14b69bab12930be37ccbf55245f462f14023fb052
match /sys/kernel/notes 703247631b40f38c0b24b02205d59e87ccf91525b0fc2899a33dbe8d43beaa01
match "$kit/start.sh" "$digest"
match "$kit/firmware/kc.bin" efaf574d1561df85bcb227c55e6c4d9b2e8a25e7816cb5575ef02a8cc36deb9e
match "$kit/modules/xnu.ko" f08e8b66ba038504ff75b46879e5c62ac4722cb55d4849021efd53f0ac0204de
disk=$(cat "$kit/WORK-DISK")
case "$disk" in /data/*/work.img) ;; *) die disk;; esac
b=$disk.yudi/visible-ab/$tag
parent=/data/local/tmp/.fki-extents-ed4b68f1-1230
snap=$parent/incident-$owner
private "$parent"
private "$snap"
[ "$(readlink -f "$disk")" = "$disk" ] && [ "$(stat -c '%u:%g:%a:%h:%s' "$disk")" = 0:0:600:1:50000000000 ] || die disk
[ "$(stat -c '%u:%g:%a:%h:%s' "$snap/work.img")" = 0:0:600:1:50000000000 ] &&
    [ ! -L "$snap/work.img" ] && [ "$(stat -c %i "$disk")" != "$(stat -c %i "$snap/work.img")" ] || die copy
# The operator retained the manifest digest off-device after hashing BOTH
# 50 GB files. Bind that proof to their metadata and the preserved failure.
snapshot() {
    match "$snap/SHA256SUMS" "$proof"
    (cd "$snap" && tail -n +2 SHA256SUMS | cmp -s - metadata.sha256 &&
        sha256sum -c metadata.sha256 >/dev/null) || die metadata
    [ "$(identity "$disk")" = "$(cat "$snap/disk.identity")" ] &&
        [ "$(identity "$snap/work.img")" = "$(cat "$snap/copy.identity")" ] &&
        cmp -s "$disk.yudi/yudi-payload.img" "$snap/yudi-payload.img" &&
        cmp -s "$r/.recovery-result" "$snap/result" &&
        cmp -s "$r/active.conf" "$snap/active.conf" || die stale
    match "$snap/result" "$record"
}
pid=$(cat "$b.insmod.pid"); sup=$(cat "$b.insmod.supervisor.pid")
born=$(cat "$b.insmod.starttime")
number "$pid"; number "$sup"; number "$born"
ctrl=$(stamp "$owner")
number "$ctrl"
[ "$(cat "$b.boot-id")" = "$boot" ] || die boot
grep -Fxq 'YUDI_FIT_PAIR_OK slot=_a kernel=d8e7b436b46c6ff9431ad659a8381da7a6d2c6a7 boot=691f9d1764982f96 module=f08e8b66ba038504' "$b.boot.log" || die fit
awk -v pid="$pid" -v sup="$sup" -v stamp="$born" -v boot="$boot" '
/event=supervisor_start / {if (++n!=1 || $3!="pid="sup || $NF!="boot_id="boot) bad=1}
/event=worker_start / {if (++n!=2 || $3!="pid="pid || $4!="starttime="stamp) bad=1}
/event=worker_exit / {if (++n!=3 || $3!="pid="pid || $4!="exit_code=0") bad=1}
/event=supervisor_exit / {if (++n!=4 || NF!=3 || $3!="exit_code=0") bad=1}
END {exit (bad || n!=4)}' "$b.insmod.status" || die loader
cause() {
    awk -v tag="$tag" '
/YUDI_STARTUP_CAPTURE_READY / {if (++marks!=1 || $NF!=tag) bad=1; next}
marks && /guest halted, run ended|guest requested restart|CPU did not leave XNU|arm_init returned|XNU took a fault/ {bad=1}
marks && /fki: xnu: XNU panic:/ {if (++n!=1) bad=1}
marks && /"default packetCompletion\(\)" @IOSkywalkPacketQueue.cpp:321/ {if (++n!=2) bad=1}
marks && /panic caller 0xfffffff00960a7e4$/ {if (++n!=3) bad=1}
marks && /frame 0xfffffff009609e5c$/ {if (++n!=4) bad=1}
marks && /frame 0xfffffff008031914$/ {if (++n!=5) bad=1}
marks && /fki: xnu: run stopped by the host \(stop_run\)/ {if (n!=5) bad=1; stops++}
marks && /fki: xnu: run ended by stage hook/ {if (++n!=6 || !stops || $NF!="0x0000000000000001") bad=1}
END {exit (bad || marks!=1 || n!=6)}' "$b.kernel.log" || die cause
}
# The offer is pending, with no export or fence. An issued loan pins
# THIS_MODULE. A zero kernel refcount is independently REQUIRED at release.
unissued() {
    [ "$1" = 'enabled=1 stopped=1 seq=1 pages=1 owner=0 wait_mask=0 failed=0 grants=0 bytes=0 begins=0 sync_fd=0 completed=0 returned=0' ]
}
guard() {
    snapshot
    cause
    private "$live"
    [ "$(stamp "$owner")" = "$ctrl" ] &&
        [ "$(tr '\000' ' ' <"/proc/$owner/cmdline")" = 'sh /system/bin/yudi-recovery.sh run ' ] &&
        [ -f "$live/stop" ] && [ ! -L "$live/stop" ] || die owner
    for f in "/proc/$pid" "/proc/$sup" "$r/.upgrade-pending" "$r/.fox-next"; do
        [ ! -e "$f" ] && [ ! -L "$f" ] || die busy
    done
    printf 'revision=%s\nlauncher_sha256=%s\n' "$rev" "$digest" | cmp -s - "$r/active.conf" || die active
    printf 'format=YUDI_REC1\nlauncher_sha256=%s\nsession=%s\nstep=monitor\nstatus=failed\nreason=halt-unconfirmed\n' \
        "$digest" "$session" | cmp -s - "$r/.recovery-result" || die receipt
    [ "$(cat "$m/initstate")" = live ] && [ "$(cat "$m/parameters/stop_run")" = 1 ] &&
        [ "$(cat "$m/parameters/disk")" = "$disk" ] &&
        [ "$(cat /sys/module/firmware_class/parameters/path)" = "$kit/firmware" ] || die module
    unissued "$(cat "$m/parameters/fki_loan_status")" || die loan
    awk 'BEGIN {for(i=1;i<ARGC;i++){
        if ((getline line < ARGV[i])>0 && line ~ /^[0-9]+ \(xnu-(cpu|monitor|fb)\) [A-Z] 2 /) exit 2
        close(ARGV[i]) } exit 0 }' /proc/[0-9]*/stat || die threads
}
worker() {
    id=$(cat "$b.$1.pid"); start=$(cat "$b.$1.starttime")
    number "$id"; number "$start"
    [ "$id" -gt 1 ] && [ "$(stamp "$id")" = "$start" ] &&
        tr '\000' '\n' <"/proc/$id/cmdline" | grep -Fxq "$kit/$2" || die worker
    [ "$(readlink "/proc/$id/fd/$3")" = "/dev/$4" ] || die endpoint
}
guard
worker host bin/xm2v-hostcall 4 xnu-hostcall
worker bridge bin/display-bridge 13 xnufb
[ "$(cat "$m/refcnt")" = 1 ] && [ -z "$(ls "$m/holders")" ] || die busy
echo RX_EXIT_INSPECTED
[ "$mode" = release-host ] || exit 0
finish() {
    guard
    worker "$@"
    kill -TERM "$id" || die term
    for n in $(seq 1 15); do
        if [ ! -e "/proc/$id" ]; then echo "stopped=$1"; return 0; fi
        sleep 1
    done
    die pending
}
finish bridge bin/display-bridge 13 xnufb
finish host bin/xm2v-hostcall 4 xnu-hostcall
sync
guard
[ "$(cat "$m/refcnt")" = 0 ] && [ -z "$(ls "$m/holders")" ] || die referenced
echo XNU_NO_REFERENCES
rmmod xnu || die unload
echo XNU_REMOVED
for n in $(seq 1 45); do [ ! -e "/proc/$owner" ] && break; sleep 1; done
for f in "/proc/$owner" "$live" "$m" /sys/module/yudi_scanout /sys/module/yudi_dma16; do
    [ ! -e "$f" ] || die residual
done
[ "$(cat /sys/module/firmware_class/parameters/path)" != "$kit/firmware" ] || die firmware
snapshot
echo RX_EXIT_RELEASED_ORIGINAL_FAILURE_PRESERVED
