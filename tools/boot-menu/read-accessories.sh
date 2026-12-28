#!/system/bin/sh
# SPDX-License-Identifier: MIT
# OrangeFox/yudi: static capabilities only. Never read an input event stream.
set -eu
case "$#:${1-}" in
    0:) ;;
    1:--keyboard-module) exec 2>/dev/null ;;
    *) exit 2 ;;
esac
test "$(getprop ro.product.device)" = yudi
test "$(getprop init.svc.recovery)" = running

node=/proc/device-tree/soc/i2c@a94000/nanosic@4c/compatible
i2c=/sys/bus/i2c/devices/7-004c
compatible=0
if [ -r "$node" ] && tr '\000' '\n' < "$node" | grep -qx 'nanosic,803'; then
    compatible=1
fi

if [ "$#" = 1 ]; then
    # Mirror read-wifi-module.sh. Only the active slot, no fallback mount.
    test "$compatible" = 1
    test -d "$i2c"
    case "$(getprop ro.boot.slot_suffix)" in
        _a) slot=_a ;;
        _b) slot=_b ;;
        *) exit 1 ;;
    esac
    orig=$(readlink /proc/self/ns/mnt)
    test -n "$orig"
    export orig slot
    exec unshare -m /system/bin/sh -eu <<'READONLY'
test "$orig" != "$(readlink /proc/self/ns/mnt)"
mount -o rprivate -t none none / >/dev/null
test "$(grep -c ' shared:' /proc/self/mountinfo)" = 0
d=$(mktemp -d /tmp/rec-kbd.XXXXXX)
trap 'umount "$d" >/dev/null 2>&1 || :; rmdir "$d"' EXIT
mount -r -t erofs -o noexec,nodev,nosuid "/dev/block/mapper/vendor_dlkm$slot" "$d" >/dev/null
driver="$d/lib/modules/nanosic_driver.ko"
test "$(readlink -f "$driver")" = "$driver"
test -f "$driver"
test "$(modinfo -F name "$driver")" = nanosic_driver
cat "$driver"
READONLY
fi

# Print only fixed labels and counts. Never echo names of user devices,
# addresses, identifiers, key bitmaps, active key states or pen positions.
exec 2>/dev/null
has() { if [ -e "$1" ]; then printf 1; else printf 0; fi; }
printf 'keyboard nanosic=%s i2c=%s bound=%s module=%s\n' "$compatible" \
    "$(has "$i2c")" "$(has "$i2c/driver")" "$(has /sys/module/nanosic_driver)"
printf 'stylus nt36532=%s mipp_pen=%s pen_node=%s\n' "$(has /sys/module/nt36532_touch)" "$(has /sys/class/mipp_pen)" "$(has /dev/mipp_pen0)"
hci=0
for dev in /sys/class/bluetooth/hci[0-9]*; do
    if [ -d "$dev" ]; then hci=$((hci+1)); fi
done
printf 'bluetooth module=%s hci=%s hidp=%s uhid=%s\n' \
    "$(has /sys/module/bluetooth)" "$hci" "$(has /sys/module/hidp)" "$(has /dev/uhid)"

for dev in /sys/class/input/event*; do
    [ -d "$dev/device" ] || continue
    event=${dev##*/}
    case "${event#event}" in ''|*[!0-9]*) continue ;; esac
    bus=$(cat "$dev/device/id/bustype") || continue
    case "$bus" in
        001c)
            model=$(cat "$dev/device/name") || continue
            case "$model" in
                NVTCapacitivePenM80p|NVTCapacitivePenP81c) ;;
                *) continue ;;
            esac
            printf 'pen model=%s\n' "$model"
            # -p exits after capabilities. Reconstruct only allowed axes and limits.
            getevent -lp "/dev/input/$event" | awk '
                $1=="ABS" && $2=="(0003):" {$1=$2=""; $0=$0}
                $1~/^ABS_(X|Y|PRESSURE|DISTANCE|TILT_X|TILT_Y)$/ && $2==":" &&
                    $3=="value" && $5=="min" && $6~/^-?[0-9]+,$/ &&
                    $7=="max" && $8~/^-?[0-9]+,?$/ {
                        gsub(/,/, "", $6); gsub(/,/, "", $8)
                        printf "axis=%s min=%s max=%s\n", $1, $6, $8
                    }'
            continue ;;
        0006) continue ;; # OrangeFox Virtual Touch advertises every key.
        0005) kind=bluetooth ;;
        0003) kind=usb ;;
        0018) kind=i2c ;;
        *) kind=other ;;
    esac
    # Linux sysfs capabilities are static. Last word on arm64 has bits 0..63.
    # KEY_A(30) + KEY_ENTER(28) + KEY_SPACE(57) exclude volume-only devices.
    if awk 'length($NF)>=15 && substr($NF,length($NF)-7,1)~/[57dDfF]/ &&
        substr($NF,length($NF)-14,1)~/[2367aAbBeEfF]/ {ok=1}
        END { exit !ok }' "$dev/device/capabilities/key"; then
        printf 'keyboard evdev=1 bus=%s\n' "$kind"
    fi
done
