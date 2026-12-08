#!/system/bin/sh
set -eu
s=/data/local/tmp/xnu-native-e2e-test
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
    install|restore) single=-s; ram=4200 ;;
    desktop) single=; ram=6000 ;;
    *) fail 'mode must be install, restore or desktop' ;;
esac
test ! -d /sys/module/xnu || fail 'xnu module is already loaded'
test -r /data/local/tmp/yudi-commit-rollout-20261206/firmware/kc.bin || fail 'kernel collection is unreadable'
test "$(stat -c '%i %s' "/data/local/tmp/yudi-redeploy-20261207/work-disk.img")" = "923406 50000000000" || fail 'recovery disk identity differs from saved identity'
test "$(stat -c %i "/data/local/tmp/yudi-redeploy-20261207/work-disk.img")" != "$(stat -c %i "$b/mac2.img")" || fail 'recovery disk aliases the source disk'
test "$(sha256sum /data/local/tmp/yudi-commit-rollout-20261206/firmware/kc.bin | cut -d ' ' -f1)" = 2d5815ae86862f4be7edd22ed77e6f69264e99657cb2d5acd04c41bc4f58b873 || fail 'candidate KC checksum'
test "$(sha256sum /data/local/tmp/yudi-commit-rollout-20261206/firmware/trustcache.bin | cut -d ' ' -f1)" = 4509f1a68f09883401186c84127f87d52795c22dda8002b2b2743ce8fe62e3e9 || fail 'original trustcache checksum'
test "$(sha256sum /data/local/tmp/yudi-redeploy-20261207/xnu.ko | cut -d ' ' -f1)" = e42c81eb1fb4e675d6885e366d219d31b090ae4c7be5d2a3831540353c58c244 || fail 'candidate writer checksum'
phase=scanout-provider
test -d /sys/module/yudi_scanout || fail 'scanout provider failed readiness or identity check'
phase=prepare-input
printf '%s' /data/local/tmp/yudi-commit-rollout-20261206/firmware > /sys/module/firmware_class/parameters/path
: > "$s/console"
: > "$s/input"
: > "$r/venus-fb.raw"
phase=insmod
printf 'BOOT_INSMOD disk=%s ram_mb=%s shared_copy_only=1\n' "/data/local/tmp/yudi-redeploy-20261207/work-disk.img" "$ram"
exec insmod /data/local/tmp/yudi-redeploy-20261207/xnu.ko mode=3 yudi_copy_no_syscfg=1 cpus=4 cpu_first=4 ram_mb="$ram" image=kc.bin trustcache=trustcache.bin \
    disk="/data/local/tmp/yudi-redeploy-20261207/work-disk.img" root_uuid=49BC9FF5-8118-4EA9-BF64-A17FFA8A427C \
    boot_uuid=B1C12A9D-4029-4518-BD7A-58F9F2A50DB5 preboot_uuid=B1C12A9D-4029-4518-BD7A-58F9F2A50DB5 \
    console_in="$s/console" input_in="$s/input" fb_direct=1 fb_live_ms=0 \
    keystore="$s/keystore.bin" hostdisk="$s/desktop-zero/m2v.img" hostdisk_rw=0 quiet_console=1 perf=1 \
    bootargs="\"$single -v amfi_get_out_of_my_way=1 lp-sip0=0x802 yudi-direct-frames=1 yudi-shared-copy-only=1 bt-transport-override=10\""
