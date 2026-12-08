#!/system/bin/sh
# Install a rendered guest bundle payload into the macOS work disk from the
# tablet itself (no computer needed).
#
# usage: install-guest-bundle.sh PAYLOAD_IMG GUEST_INSTALL_SH
#
# The script boots the work disk in single-user mode through xnu.ko, feeds the
# rendered transaction (tools/guest-install.sh.in) to the guest console and
# waits for its result. On success it reboots the tablet; run
# tools/on-device/start-desktop.sh afterwards.
#
# Paths default to the validated development layout and can be overridden:
#   XNU_E2E_DIR       /data/local/tmp/xnu-native-e2e-test
#   XNU_BOOT_DIR      /data/local/tmp/yudi-redeploy-20261207
#   XNU_FIRMWARE_DIR  /data/local/tmp/yudi-commit-rollout-20261206/firmware
#   XNU_WORK_DISK     $XNU_BOOT_DIR/work-disk.img
#   ROOT_UUID / BOOT_UUID / PREBOOT_UUID
set -eu

payload=${1:?usage: install-guest-bundle.sh PAYLOAD_IMG GUEST_INSTALL_SH}
install_script=${2:?missing rendered guest-install.sh}
e2e=${XNU_E2E_DIR:-/data/local/tmp/xnu-native-e2e-test}
boot=${XNU_BOOT_DIR:-/data/local/tmp/yudi-redeploy-20261207}
firmware=${XNU_FIRMWARE_DIR:-/data/local/tmp/yudi-commit-rollout-20261206/firmware}
work_disk=${XNU_WORK_DISK:-$boot/work-disk.img}
root_uuid=${ROOT_UUID:-49BC9FF5-8118-4EA9-BF64-A17FFA8A427C}
boot_uuid=${BOOT_UUID:-B1C12A9D-4029-4518-BD7A-58F9F2A50DB5}
preboot_uuid=${PREBOOT_UUID:-B1C12A9D-4029-4518-BD7A-58F9F2A50DB5}
console=$e2e/console
input=$e2e/input

test -r "$payload" || { echo "payload not readable: $payload" >&2; exit 2; }
test -r "$install_script" || { echo "guest install script not readable: $install_script" >&2; exit 3; }
test ! -d /sys/module/xnu || { echo "xnu module is already loaded" >&2; exit 4; }

setenforce 0
insmod "$boot/yudi_dma16.ko"
insmod "$boot/yudi_scanout.ko"
printf '%s' "$firmware" > /sys/module/firmware_class/parameters/path
: > "$console"
: > "$input"

echo "YUDI_ON_DEVICE_INSTALL_BOOT payload=$payload"
insmod "$boot/xnu.ko" mode=3 yudi_copy_no_syscfg=1 cpus=4 cpu_first=4 ram_mb=4200 \
    image=kc.bin trustcache=trustcache.bin disk="$work_disk" \
    root_uuid="$root_uuid" boot_uuid="$boot_uuid" preboot_uuid="$preboot_uuid" \
    console_in="$console" input_in="$input" fb_direct=1 fb_live_ms=0 \
    keystore="$e2e/keystore.bin" hostdisk="$payload" hostdisk_rw=0 \
    quiet_console=1 perf=1 \
    bootargs="-s -v yudi-direct-frames=1 yudi-shared-copy-only=1 bt-transport-override=10" \
    >/dev/null 2>&1 &
xnu_insmod=$!

# Wait for the single-user shell, then write and run the transaction.
shell_ready=0
for i in $(seq 1 120); do
    if dmesg | grep -aq -- '-sh-3.2#'; then shell_ready=1; break; fi
    sleep 2
done
[ "$shell_ready" = 1 ] || { echo "single-user shell did not appear" >&2; exit 5; }

feed() {
    printf '%s\n' "$1" >> "$console"
    sleep 0.5
}

# /private/var/tmp lives on the Data volume; mount it before writing the
# transaction file. These are the same commands the single-user banner lists.
feed '/sbin/mount -P 1'
feed '/usr/libexec/init_data_protection'
feed '/sbin/mount -P 2'
feed '/sbin/mount -uw /System/Volumes/Data'
sleep 2

feed "/bin/cat > /private/var/tmp/yudi-install.sh <<'YUDI_EOF'"
while IFS= read -r line; do
    feed "$line"
done < "$install_script"
feed 'YUDI_EOF'
feed '/bin/sh -eu /private/var/tmp/yudi-install.sh'
feed '/bin/echo YUDI_INSTALL_RC=$?'

result=""
for i in $(seq 1 240); do
    # Only the executed result has a digit; the typed line echoes '=$?'.
    result=$(dmesg | grep -a 'YUDI_INSTALL_RC=[0-9]' | tail -1 || true)
    [ -n "$result" ] && break
    sleep 2
done
dmesg | grep -a 'darwin console' | sed -e 's/.*darwin console: //' \
    | grep -a 'YUDI_INSTALL\|YUDI_PAYLOAD\|YUDI_CODESIGN\|YUDI_BACKUP' | tail -8

case "$result" in
    *'YUDI_INSTALL_RC=0'*)
        echo "YUDI_ON_DEVICE_INSTALL_OK rebooting"
        sync
        reboot
        ;;
    *)
        echo "YUDI_ON_DEVICE_INSTALL_FAILED result=$result" >&2
        echo "the guest is still running in single-user mode; inspect the console output" >&2
        exit 6
        ;;
esac
