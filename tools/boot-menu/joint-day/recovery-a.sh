#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Only the tested yudi A-slot upgrade; no reboot, Boot, slot switch or user data edits.
set -eu
umask 077
fail() { echo "joint-day: $*" >&2; exit 1; }
check() {
    got=$(sha256sum "$1") || return 1
    test "${got%% *}" = "$2"
}
regular() {
    test -f "$1" && test ! -L "$1" && test "$(stat -c '%u:%h:%s' "$1")" = "0:1:$2" &&
        check "$1" "$3" || fail "invalid $1"
}
old=5ac36f4cb05fbe63a2de888c6ecb9d8efa13d27fab0a547d5f4a2952089fa901
new=2150dc81f94d494bb4d0fd95113f69c0eb6aa9bc8e9c9a6fc7108a877343c078
before=b547db4849179a974e1cc46b176a16ea4eef61d9e19491cf801e260e0f58a611
after=e7f4e3b6711cd2d848df9d78533dce99bec02ad1f13fd393a8f09306c408472e
owner=/data/adb/yudi-macos
base=/data/local/tmp/.yudi-joint-ca5ff38e
rec=/dev/block/by-name/recovery_a
boot=/dev/block/by-name/boot_a
test "$#" = 1 || fail action
case "$1" in backup|install-e7f4e3b6|restore-5ac36f4c) ;; *) fail action;; esac
test "$(id -u)" = 0 && test "$(getprop ro.product.device)" = yudi &&
    test "$(getprop ro.product.model)" = 2307BRPDCC && test "$(getprop ro.boot.slot_suffix)" = _a &&
    test "$(cat /sys/class/power_supply/battery/capacity)" -ge 45 || fail device
test -b "$rec" && test "$(readlink -f "$rec")" = /dev/block/sde28 &&
    test "$(blockdev --getsize64 "$rec")" = 104857600 &&
    test -b "$boot" && test "$(readlink -f "$boot")" = /dev/block/sde14 &&
    test "$(blockdev --getsize64 "$boot")" = 201326592 || fail layout
check "$boot" 691f9d1764982f967a3b10fdd22fb6bee003abcd0029d0c3cdd7d996227b74a2 || fail Boot
check /sys/kernel/notes 703247631b40f38c0b24b02205d59e87ccf91525b0fc2899a33dbe8d43beaa01 || fail kernel
for x in "$base" "$owner"; do
    test "$(readlink -f "$x")" = "$x" && test "$(stat -c '%u:%g:%a' "$x")" = 0:0:700 ||
        fail "directory $x"
done
cd "$base"
test -f "$owner/.select.lock" && test ! -L "$owner/.select.lock" &&
    test "$(stat -c '%u:%h' "$owner/.select.lock")" = 0:1 || fail lock
exec 9>>"$owner/.select.lock"
flock -n 0 <&9 || fail busy
idle() {
    for d in /sys/module/xnu /sys/module/yudi_dma16 /sys/module/yudi_scanout \
            /tmp/yudi-recovery-live "$owner/.fox-next" "$owner/.upgrade-pending"; do
        test ! -e "$d" && test ! -L "$d" || fail "busy $d"
    done
}
idle
active="$owner/active.conf"
check "$owner/releases/kit-b547db4849179a97/start.sh" "$before" || fail previous
previous=a100e957136436f8d32953e1dd7c19b1d091f083dd5f646cd29166d90bce3ed6
if test "$1" = restore-5ac36f4c; then
    check "$rec" "$new" || fail 'unexpected current recovery'
    # Both direct and historical two-step migrations must first select
    # the exact previous runtime from stopped Android. Never boot the bridge.
    check "$active" "$previous" || fail 'restore b547 selection before its recovery'
else
    check "$rec" "$old" && check "$active" "$previous" || fail 'unexpected base'
    check "$owner/releases/kit-e7f4e3b6711cd2d8/start.sh" "$after" || fail 'stage joint release first'
    regular recovery.img 104857600 "$new"
fi
if test "$1" = backup; then
    mkdir -m 700 rollback
    cat "$rec" >rollback/recovery.img
    sync
    regular rollback/recovery.img 104857600 "$old"
    echo "YUDI_REC_BACKUP_OK $old"
    exit 0
fi
test "$(readlink -f rollback)" = "$base/rollback" || fail 'rollback directory'
regular rollback/recovery.img 104857600 "$old"
write_verify() {
    dd if="$1" of="$rec" bs=4194304 && sync && check "$rec" "$2"
}
idle
trap '' HUP
if test "$1" = restore-5ac36f4c; then
    write_verify rollback/recovery.img "$old" || fail 'recovery write failed; stay in session'
    echo "YUDI_REC_RESTORED $old"
elif write_verify recovery.img "$new"; then
    echo "YUDI_REC_WRITTEN $new"
else
    write_verify rollback/recovery.img "$old" || fail 'recovery write failed; stay in session'
    fail 'previous recovery restored'
fi
