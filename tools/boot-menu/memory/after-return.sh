#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Operator-only, after a verified normal halt. Neither selects nor boots a kit.
# Run from a directory containing the two verified diagnostic binaries.
set -eu
export LC_ALL=C
die() { echo "REC_IDLE_REFUSED reason=$1" >&2; exit 2; }
[ "$#" = 2 ] || die arguments
digest=$1
session=$2
r=/data/adb/yudi-macos
[ "$(id -u)" = 0 ] && [ "$(getprop ro.product.device)" = yudi ] &&
    [ "$(getprop init.svc.recovery)" = running ] &&
    [ "$(getprop twrp.user.0.decrypt)" = 1 ] || die context
case "$digest" in ''|*[!a-f0-9]*) die digest;; esac
[ "${#digest}" = 64 ] || die digest
revision=kit-$(printf %.16s "$digest")
release=$r/releases/$revision
boot=$(cat /proc/sys/kernel/random/boot_id)
owner=${session##*-}
case "$owner" in ''|0*|*[!0-9]*) die session;; esac
[ "$boot-$owner" = "$session" ] || die boot
check() {
    printf 'revision=%s\nlauncher_sha256=%s\n' "$revision" "$digest" |
        cmp -s - "$r/active.conf" || die changed
    printf 'format=YUDI_REC1\nlauncher_sha256=%s\nsession=%s\nstep=return\nstatus=returned\nreason=none\n' \
        "$digest" "$session" | cmp -s - "$r/.recovery-result" || die receipt
}
check
# Verify the selected launcher and release before reading its disk identity.
sh /system/bin/yudi-launch.sh --check "$r" || die launcher
sh "$release/start.sh" --check recovery || die kit
disk=$(cat "$release/WORK-DISK")
[ -f "$disk" ] && [ "$(readlink -f "$disk")" = "$disk" ] &&
    [ "$(stat -c '%u:%g:%a:%h' "$disk")" = 0:0:600:1 ] || die disk
inode=$(stat -c %i "$disk")
bytes=$(stat -c %s "$disk")
grep -Fxq "disk=$disk" "$release/boot-probe.sh" &&
    grep -Fq 'test "$(stat -c '\''%h %i %s'\'' "$disk")" = "1 '"$inode $bytes"'" || fail ' \
        "$release/boot-probe.sh" || die binding
snapshot() {
    ./residency "$disk"
    stat -c '%i:%s:%Y:%Z:%b' "$disk"
    grep -E '^(MemFree|MemAvailable|Dirty|Writeback|Cached):' /proc/meminfo
}
snapshot
check
# The helper rechecks the inode, path, exclusive selection lock and module state.
./release-idle "$disk" "$inode" "$bytes"
snapshot
