#!/system/bin/sh
# SPDX-License-Identifier: MIT
# yudi only. All firmware staging is in the recovery ramdisk.
set -eu
umask 077
test "$(getprop ro.product.device)" = yudi
test "$(getprop init.svc.recovery)" = running
test -d /sys/bus/platform/drivers/cnss2/b0000000.qcom,cnss-qca6490
test -d /sys/bus/pci/drivers/cnss_pci/0000:01:00.0
test "$(uname -r)" = 5.10.272
# request_firmware() can load the rootfs configuration, but the yudi
# persist mount is not a firmware directory. Do not follow a link into it
# in the driver. Keep the board payload byte-for-byte, including binary SKUs.
stage_board() {
    src=/mnt/vendor/persist/wlan/wlan_mac.bin
    dst=$1/wlan_mac.bin
    test "$(readlink -f "$src")" = "$src"
    test -f "$src" && test ! -L "$src" || return 1
    test "$(stat -c '%u' "$src")" = 0
    bytes=$(stat -c '%s' "$src")
    test "$bytes" -gt 0 && test "$bytes" -le 4096 || return 1
    test "$(readlink -f "$1")" = "$1"
    test ! -e "$dst" && test ! -L "$dst" || return 1
    # Private, newly created staging directory on ramdisk. Limit the read
    # even if a subsequent write to persist races the initial stat.
    dd if="$src" of="$dst" bs=4097 count=1 2>/dev/null
    chmod 600 "$dst"
    test "$(stat -c '%u:%a:%s' "$dst")" = "0:600:$bytes"
    cmp -s "$src" "$dst"
    echo "YUDI_WIFI_BOARD_STAGED bytes=$bytes"
}
if test "${1:-}" = --check-board; then
    d=$(mktemp -d /tmp/yudi-board.XXXXXX)
    trap 'rm -f "$d/wlan_mac.bin"; rmdir "$d"' EXIT
    stage_board "$d"
    exit 0
fi
test "$#" = 0
test ! -d /sys/module/xnu
test ! -d /sys/module/qca6490
test ! -e /sys/class/net/wlan0
test "$(cat /sys/module/firmware_class/parameters/path)" = /lib/firmware
test -s /vendor/firmware_mnt/image/qca6490/amss.bin
for m in cnss2 mi_cnss_statistic cfg80211 hwid cnss_prealloc cnss_nl cnss_utils; do
    test -d "/sys/module/$m"
done
slot=$(getprop ro.boot.slot_suffix)
case "$slot" in _a|_b) ;; *) exit 1;; esac
orig=$(readlink /proc/self/ns/mnt)
export orig slot
# Copy before entering the private vendor mount namespace.
fw=/lib/firmware
test "$(readlink -f "$fw")" = "$fw"
test ! -e "$fw/wlan" && test ! -L "$fw/wlan" || exit 1
mkdir -p "$fw/wlan/qca_cld/qca6490"
stage_board "$fw/wlan/qca_cld/qca6490"
unshare -m /system/bin/sh -eu <<'MOUNT'
test -n "$orig" && test "$orig" != "$(readlink /proc/self/ns/mnt)" || exit 1
mount -o rprivate -t none none /
test "$(grep -c ' shared:' /proc/self/mountinfo)" = 0
d=$(mktemp -d /tmp/rec-radio.XXXXXX)
mkdir "$d/v" "$d/m"
trap 'umount "$d/v" 2>/dev/null || :; umount "$d/m" 2>/dev/null || :; rmdir "$d/v" "$d/m" "$d"' EXIT
mount -r -t erofs -o noexec,nodev,nosuid "/dev/block/mapper/vendor$slot" "$d/v"
mount -r -t erofs -o noexec,nodev,nosuid "/dev/block/mapper/vendor_dlkm$slot" "$d/m"
ko=$d/m/lib/modules/qca_cld3_qca6490.ko
test "$(readlink -f "$ko")" = "$ko"
test "$(sha256sum "$ko" | cut -d' ' -f1)" = d7e2731c98e294b0af9e03d1efc666aedb41561686b246e7caf1ec1ede6ddd34
cfg=$d/v/etc/wifi/qca6490/WCNSS_qcom_cfg.ini
test -s "$cfg"
test "$(readlink -f "$cfg")" = "$cfg"
fw=/lib/firmware
test "$(readlink -f "$fw")" = "$fw"
test -f "$fw/wlan/qca_cld/qca6490/wlan_mac.bin"
if [ ! -e "$fw/qca6490" ]; then ln -s /vendor/firmware_mnt/image/qca6490 "$fw/qca6490"; fi
test "$(readlink -f "$fw/qca6490")" = /vendor/firmware_mnt/image/qca6490
cp "$cfg" "$fw/wlan/qca_cld/qca6490/WCNSS_qcom_cfg.ini"
echo YUDI_WIFI_DRIVER_VERIFIED
insmod "$ko"
MOUNT
# Same cold-boot event as vendor/etc/init/hw/init.target.rc. The radio
# defers registration until this notification, even after a good insmod.
test "$(readlink -f /sys/kernel/cnss/fs_ready)" = /sys/devices/platform/soc/b0000000.qcom,cnss-qca6490/fs_ready
echo 1 > /sys/kernel/cnss/fs_ready
for i in $(seq 1 35); do
    if test -d /sys/class/net/wlan0; then echo YUDI_WIFI_RADIO_READY; exit 0; fi
    sleep 1
done
echo YUDI_WIFI_NO_INTERFACE >&2
exit 1
