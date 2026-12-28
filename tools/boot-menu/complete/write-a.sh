#!/system/bin/sh
# SPDX-License-Identifier: MIT
# One specific, previously backed up yudi pair. Never select a slot or edit userdata.
set -eu
umask 077
cd /data/local/tmp/.yudi-merged-a-1228
die() { echo "refused: $*" >&2; exit 1; }
hash_ok() { test "$(sha256sum "$1" | cut -d ' ' -f1)" = "$2"; }
check_file() {
    test -f "$1" && test ! -L "$1" && test "$(stat -c %s "$1")" = "$2" &&
        hash_ok "$1" "$3" || die "$1 size or digest"
}
old_boot=4a478ef84f4476c960286fc8cb92e9cf389a0a089db598db9dc287cad3a1f0fa
old_rec=917d5ad61f904a21f902dcd685fcbb43ed2d81d9385a4bd9cca997d8570d9b83
new_boot=691f9d1764982f967a3b10fdd22fb6bee003abcd0029d0c3cdd7d996227b74a2
new_rec=5ac36f4cb05fbe63a2de888c6ecb9d8efa13d27fab0a547d5f4a2952089fa901
boot=/dev/block/by-name/boot_a
rec=/dev/block/by-name/recovery_a
root=/data/adb/yudi-macos
test "$#" = 1 && test "$1" = install-b547db48 || die action
test "$(getprop ro.product.device)" = yudi && test "$(getprop ro.product.model)" = 2307BRPDCC &&
    test "$(getprop ro.boot.slot_suffix)" = _a && test "$(getprop init.svc.recovery)" = running &&
    test "$(getprop twrp.user.0.decrypt)" = 1 && test "$(cat /sys/class/power_supply/battery/capacity)" -ge 45 ||
    die device
test -b "$boot" && test -b "$rec" && test "$(readlink -f "$boot")" = /dev/block/sde14 &&
    test "$(readlink -f "$rec")" = /dev/block/sde28 &&
    test "$(blockdev --getsize64 "$boot")" = 201326592 &&
    test "$(blockdev --getsize64 "$rec")" = 104857600 || die layout
idle() {
    for path in /sys/module/xnu /sys/module/yudi_scanout /sys/module/yudi_dma16 \
        /tmp/yudi-recovery-live "$root/.fox-next" "$root/.upgrade-pending"; do
        test ! -e "$path" || die "busy $path"
    done
    hash_ok "$root/active.conf" 556236383980882ab03838e5a0639622fa80bf44027f8df2dfe00331824b3033 || die active
}
idle
check_file rollback/boot.img 201326592 "$old_boot"
check_file rollback/recovery.img 104857600 "$old_rec"
check_file boot.img 201326592 "$new_boot"
check_file recovery.img 104857600 "$new_rec"
hash_ok "$root/releases/kit-b547db4849179a97/start.sh" b547db4849179a974e1cc46b176a16ea4eef61d9e19491cf801e260e0f58a611 || die staged
hash_ok "$boot" "$old_boot" && hash_ok "$rec" "$old_rec" || die original
write_one() {
    dd if="$1" of="$2" bs=4194304 && sync && hash_ok "$2" "$3" &&
        echo "verified $2 $3"
}
idle
if ! write_one recovery.img "$rec" "$new_rec"; then
    write_one rollback/recovery.img "$rec" "$old_rec" || die 'recovery restore failed, stay in REC'
    die 'recovery restored'
fi
if ! write_one boot.img "$boot" "$new_boot"; then
    write_one rollback/boot.img "$boot" "$old_boot" || die 'boot restore failed, stay in REC'
    write_one rollback/recovery.img "$rec" "$old_rec" || die 'recovery restore failed, stay in REC'
    die 'original pair restored'
fi
echo YUDI_COMPLETE_A_VERIFIED
