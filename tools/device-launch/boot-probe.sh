#!/system/bin/sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
disk=@WORK_DISK@
s=$disk.yudi
r=$s/visible-ab
b=/data/local/tmp/xnu
phase=preconditions
finish() {
    code=$?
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
phase=scanout-provider
test -d /sys/module/yudi_scanout || fail 'scanout provider failed readiness or identity check'
phase=prepare-input
umask 077
if [ ! -e "$s" ]; then mkdir -m 700 "$s"; fi
test "$(readlink -f "$s")" = "$s" && test "$(stat -c '%u:%g:%a' "$s")" = 0:0:700 || fail 'unexpected disk state directory'
mkdir -p "$r"
# Store the read-only transfer disk alongside the writable image. Only the
# launcher reads the protected release; XNU workers need ordinary disk I/O.
transfer=$(mktemp "$s/.payload-XXXXXXXX")
cat "$here/guest/yudi-payload.img" > "$transfer"
cmp -s "$here/guest/yudi-payload.img" "$transfer" || fail 'transfer disk copy'
mv -f "$transfer" "$s/yudi-payload.img"
if ! test -e "$s/keystore.bin"; then
    dd if=/dev/zero of="$s/keystore.bin" bs=1048576 count=1 || fail 'keystore creation failed'
fi
test "$(stat -c %s "$s/keystore.bin")" = 1048576 || fail 'invalid keystore size'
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
