#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Boot-local OrangeFox update. No recovery image or partition is written.
set -eu
umask 077
r=/data/adb/yudi-native
old=/data/adb/yudi-macos
target=/system/bin/yudi-recovery.sh
original=9e8e2654d2d64ea1b58f69047c262cbe2113f5787a3a49fea15bd38412fc8d04
test "$(id -u)" = 0
test "$(getprop ro.product.device)" = yudi
test "$(getprop init.svc.recovery)" = running
test "$(getprop twrp.user.0.decrypt)" = 1
test "$(readlink -f "$old")" = "$old" && test ! -L "$old/.select.lock" || exit 1
test "$(readlink -f "$r")" = "$r" && test ! -L "$r/.select.lock" || exit 1
exec 7>"$old/.select.lock"
flock -n 0 <&7
exec 8>"$r/.select.lock"
flock -n 0 <&8
test ! -e /tmp/yudi-recovery-live
for mod in xnu yudi_gpu yudi_dma16 yudi_scanout; do test ! -d "/sys/module/$mod"; done
test ! -e "$old/.upgrade-pending"
test ! -e "$old/.fox-next"
sh /system/bin/yudi-launch.sh --check "$r"
slot=$r/releases/$(sed -n 's/^revision=//p' "$r/active.conf")
sh "$slot/start.sh" --check
entry=$slot/rec/menu.sh
stock() { test "$(sha256sum "$target" | cut -d' ' -f1)" = "$original"; }
# A recovery that goes to the selected kit by itself needs no mount.
native() { grep -q "^kit=$r\$" "$target"; }
mounted() { test "$(stat -c '%d:%i' "$entry")" = "$(stat -c '%d:%i' "$target")"; }
case "$#:${1:-}" in
    1:enable)
        if native && ! grep -Fq " $target " /proc/self/mountinfo; then
            sh "$target" check
            echo YUDI_NATIVE_MENU_READY
            exit 0
        fi
        stock
        ! grep -Fq " $target " /proc/self/mountinfo || exit 1
        sha256sum -c "$slot/rec/stock.sha256" >/dev/null
        mount -o bind "$entry" "$target"
        trap 'if mounted; then umount "$target"; fi' EXIT
        mounted
        sh "$target" check
        trap - EXIT
        echo YUDI_NATIVE_MENU_READY ;;
    1:disable)
        mounted
        umount "$target"
        stock
        echo YUDI_STOCK_MENU_RESTORED ;;
    *) exit 2 ;;
esac
