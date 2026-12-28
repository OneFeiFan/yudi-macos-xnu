#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Run under adb exec-out from OrangeFox. stdout is the binary driver only.
set -eu
test "$(getprop ro.product.device)" = yudi
test "$(getprop init.svc.recovery)" = running
test -d /sys/bus/platform/drivers/cnss2/b0000000.qcom,cnss-qca6490
case "$(getprop ro.boot.slot_suffix)" in
    _a) slot=_a ;;
    _b) slot=_b ;;
    *) exit 1 ;;
esac
orig=$(readlink /proc/self/ns/mnt)
test -n "$orig"
export orig slot
unshare -m /system/bin/sh -eu <<'READONLY'
test "$orig" != "$(readlink /proc/self/ns/mnt)"
mount -o rprivate -t none none /
test "$(grep -c ' shared:' /proc/self/mountinfo)" = 0
d=$(mktemp -d /tmp/rec-net.XXXXXX)
trap 'umount "$d" 2>/dev/null || :; rmdir "$d"' EXIT
mount -r -t erofs -o noexec,nodev,nosuid "/dev/block/mapper/vendor_dlkm$slot" "$d"
driver="$d/lib/modules/qca_cld3_qca6490.ko"
test "$(readlink -f "$driver")" = "$driver"
test -f "$driver"
test "$(modinfo -F name "$driver")" = qca6490
cat "$driver"
READONLY
