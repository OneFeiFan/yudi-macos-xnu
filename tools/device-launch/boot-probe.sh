#!/system/bin/sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
disk=@WORK_DISK@
s=$disk.yudi
r=$s/visible-ab
b=/data/local/tmp/xnu
phase=preconditions
stage= stage_id=
finish() {
    code=$?
    if [ -n "$stage" ] && [ -n "$stage_id" ] && [ ! -L "$stage" ] &&
            [ "$(stat -c '%d:%i' "$stage" 2>/dev/null)" = "$stage_id" ]; then
        rm -f "$stage" || :
    fi
    printf 'BOOT_EXIT phase=%s exit_code=%s\n' "$phase" "$code"
}
fail() { printf 'BOOT_PRECONDITION_FAILED %s\n' "$*" >&2; exit 1; }
trap finish EXIT
printf 'BOOT_START mode=%s boot_id=%s\n' "${1:-missing}" "$(cat /proc/sys/kernel/random/boot_id)"
case "${1:-}" in
    install|restore) single=-s ;;
    desktop) single= ;;
    *) fail 'mode must be install, restore or desktop' ;;
esac
check_memory=0
check_host=0
if [ "${2:-}" = --check-host ]; then check_host=1; fi
if [ "${2:-}" = --check-memory ]; then check_memory=1; fi
phase=memory
@MEMORY_PLAN@
if [ "$check_memory" = 1 ]; then exit 0; fi
phase=preconditions
test ! -d /sys/module/xnu || fail 'xnu module is already loaded'
test -f "$disk" && test "$(readlink -f "$disk")" = "$disk" || fail 'expected a regular work disk'
test "$(stat -c '%h %i %s' "$disk")" = "1 @DISK_ID@" || fail 'work disk identity differs or disk has hard links'
if test -e "$b/mac2.img"; then
    test "$(stat -Lc '%d:%i' "$disk")" != "$(stat -Lc '%d:%i' "$b/mac2.img")" || fail 'work disk aliases the source disk'
fi
test "$(sha256sum "$here/firmware/kc.bin" | cut -d ' ' -f1)" = @KC_SHA@ || fail 'candidate KC checksum'
test "$(sha256sum "$here/firmware/trustcache.bin" | cut -d ' ' -f1)" = @CACHE_SHA@ || fail 'original trustcache checksum'
test "$(sha256sum "$here/modules/xnu.ko" | cut -d ' ' -f1)" = @MODULE_SHA@ || fail 'candidate writer checksum'
# The OrangeFox probe stops before any directory, transfer or module changes.
if [ "$check_host" = 1 ]; then exit 0; fi
if [ -f "$here/WIFI-ONCE" ]; then
    test "${YUDI_RECOVERY_SOCKET:-}" = /tmp/yudi-recovery-live/display.sock || fail 'REC-only scan kit'
    test -S "$YUDI_RECOVERY_SOCKET" && test "$(getprop init.svc.recovery)" = running || fail 'missing REC socket'
    set -- "$@" rec_wifi=1
fi
phase=scanout-provider
test -d /sys/module/yudi_scanout || fail 'scanout provider failed readiness or identity check'
phase=prepare-input
umask 077
if [ ! -e "$s" ]; then mkdir -m 700 "$s"; fi
test "$(readlink -f "$s")" = "$s" && test "$(stat -c '%u:%g:%a' "$s")" = 0:0:700 || fail 'unexpected disk state directory'
# Stage in the private state directory. EXIT only removes our own uncommitted
# inode. An uncatchable interruption can leave a dotfile, never a partial key.
trap 'exit 1' HUP INT TERM
new_stage() {
    stage=$(mktemp "$s/.$1-XXXXXXXX") || fail 'cannot create staging file'
    stage_id=$(stat -c '%d:%i' "$stage") || fail 'cannot identify staging file'
}
flush_state() {
    if command -v fsync >/dev/null 2>&1; then fsync "$s"; else toybox fsync "$s"; fi ||
        fail 'cannot sync disk state directory'
}
publish_stage() {
    # -n can report success when the destination already exists.
    mv "$1" "$stage" "$2" && test ! -e "$stage" && test ! -L "$stage" ||
        fail 'state file publication failed or destination changed'
    stage= stage_id=
    flush_state
}
ordinary() { test -f "$1" && test ! -L "$1"; }
exists() { test -e "$1" || test -L "$1"; }
test ! -L "$r" || fail 'unexpected display state directory'
mkdir -p "$r"
for control in "$s/console" "$s/input" "$r/venus-fb.raw"; do
    if exists "$control"; then
        ordinary "$control" && test "$(stat -c %h "$control")" = 1 ||
            fail 'unexpected control file'
    fi
done
key="$s/keystore.bin"
if exists "$key"; then
    ordinary "$key" && test "$(stat -c '%h:%s' "$key")" = 1:1048576 ||
        fail 'invalid keystore, preserved without changes'
fi
# Keep XNU workers on the existing read-only disk. Reusing an identical copy
# avoids paying for a second payload on every boot.
src="$here/guest/yudi-payload.img"
payload="$s/yudi-payload.img"
ordinary "$src" && test -s "$src" || fail 'missing transfer disk'
prior=
if exists "$payload"; then
    ordinary "$payload" || fail 'invalid transfer disk'
    prior=$(stat -c '%d:%i' "$payload") || fail 'cannot identify transfer disk'
fi
if test -z "$prior" || ! cmp -s "$src" "$payload"; then
    new_stage payload
    dd if="$src" of="$stage" bs=1048576 conv=fsync && cmp -s "$src" "$stage" ||
        fail 'transfer disk copy'
    if test -n "$prior"; then
        # Preserve even an unrecognised local copy. A hardlink needs no
        # second data allocation and is reusable after an interrupted swap.
        digest=$(sha256sum "$payload") || fail 'cannot identify previous transfer'
        saved="$s/.payload-previous-${digest%% *}"
        if ! exists "$saved"; then
            ln -T "$payload" "$saved" || fail 'cannot preserve previous transfer'
        fi
        ordinary "$saved" && cmp -s "$payload" "$saved" ||
            fail 'unexpected previous transfer, preserved without changes'
        flush_state
        test "$(stat -c '%d:%i' "$payload")" = "$prior" ||
            fail 'transfer disk changed'
        publish_stage -T "$payload"
    else
        publish_stage -nT "$payload"
    fi
fi
if ! exists "$key"; then
    new_stage keystore
    dd if=/dev/zero of="$stage" bs=1048576 count=1 conv=fsync &&
        test "$(stat -c '%h:%s' "$stage")" = 1:1048576 || fail 'keystore creation failed'
    publish_stage -nT "$key"
fi
ordinary "$key" && test "$(stat -c '%h:%s' "$key")" = 1:1048576 || fail 'invalid keystore'
trap - HUP INT TERM
printf '%s' "$here/firmware" > /sys/module/firmware_class/parameters/path
: > "$s/console"
: > "$s/input"
: > "$r/venus-fb.raw"
phase=insmod
printf 'BOOT_INSMOD disk=%s ram_mb=%s shared_copy_only=1\n' "$disk" "$ram"
exec insmod "$here/modules/xnu.ko" mode=3 yudi_copy_no_syscfg=1 cpus=4 cpu_first=4 "$@" image=kc.bin trustcache=trustcache.bin \
    disk="$disk" root_uuid=@ROOT_UUID@ \
    boot_uuid=@BOOT_UUID@ preboot_uuid=@PREBOOT_UUID@ \
    console_in="$s/console" input_in="$s/input" fb_direct=1 fb_live_ms=0 \
    keystore="$s/keystore.bin" hostdisk="$s/yudi-payload.img" hostdisk_rw=0 quiet_console=1 perf=1 \
    bootargs="\"$single -v yudi-direct-frames=1 yudi-shared-copy-only=1 bt-transport-override=10\""
