#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Offline-generated maintenance for a *single* evidenced two-edge upgrade.
# No partition, pin, drive, guest, boot-request or active.conf changes.
set -eu
umask 077
die() { echo "YUDI_HISTORY_REFUSED $*" >&2; exit 1; }
case "$#:${1:-}" in 1:check|1:isolate|1:prepare-b547) action=$1 ;; *) die usage ;; esac
r=/data/adb/yudi-macos
new=e7f4e3b6711cd2d848df9d78533dce99bec02ad1f13fd393a8f09306c408472e
bad=51197fc408d73af2b37c697a8659d15b0ad241a31d8b1f1dd82cc551aa57c331
old=b547db4849179a974e1cc46b176a16ea4eef61d9e19491cf801e260e0f58a611
kit() { printf 'kit-%.16s' "$1"; }
unseen() { [ ! -e "$1" ] && [ ! -L "$1" ]; }
private_dir() {
    [ -d "$1" ] && [ "$(readlink -f "$1")" = "$1" ] &&
        [ "$(stat -c %u:%g:%a "$1")" = 0:0:700 ] || die directory
}
digest() {
    line=$(sha256sum "$1") || die read
    [ "${line%% *}" = "$2" ] || die digest
}
identity() {
    [ -f "$1" ] && [ ! -L "$1" ] &&
        [ "$(stat -c %u:%g:%a:%h "$1")" = 0:0:600:1 ] || die metadata
    printf 'revision=%s\nlauncher_sha256=%s\n' "$(kit "$2")" "$2" | cmp -s - "$1" || die identity
}
edge() {
    private_dir "$1"
    unseen "$1/no-default" || die ambiguous
    identity "$1/before.conf" "$2"
}
idle() {
    for node in /sys/module/xnu /sys/module/yudi_dma16 /sys/module/yudi_scanout \
                /tmp/yudi-recovery-live "$r/.fox-next" "$r/.upgrade-pending"; do
        unseen "$node" || die busy
    done
}
persist() { fsync "$1" || die 'sync-unconfirmed check-history-before-retry'; }
[ "$(id -u)" = 0 ] && [ "$(getprop ro.product.device)" = yudi ] &&
    [ "$(getprop ro.boot.slot_suffix)" = _a ] || die device
case "$(getprop init.svc.recovery)" in
    running) [ "$(getprop twrp.user.0.decrypt)" = 1 ] || die decrypt
             [ "$action" != prepare-b547 ] || die use-stopped-Android ;;
    ''|stopped) [ "$(getprop sys.boot_completed)" = 1 ] || die boot ;;
    *) die boot ;;
esac
private_dir "$r"
lock=$r/.select.lock
[ -f "$lock" ] && [ ! -L "$lock" ] && [ "$(stat -c %u:%h "$lock")" = 0:1 ] || die lock
exec 9<"$lock"
flock -n 0 <&9 || die locked
idle
slot="$r/selection-$(kit "$new")"
held="$r/.held-$(kit "$new")-$(kit "$bad")"
parent="$r/selection-$(kit "$bad")"
identity "$r/active.conf" "$new"
edge "$parent" "$old"
for id in "$new" "$bad" "$old"; do
    release="$r/releases/$(kit "$id")"
    private_dir "$release"
    [ -f "$release/start.sh" ] && [ ! -L "$release/start.sh" ] || die start
    digest "$release/start.sh" "$id"
done
if unseen "$held"; then
    edge "$slot" "$bad"
    state=exposed
else
    edge "$held" "$bad"
    if unseen "$slot"; then state=isolated
    else edge "$slot" "$old"; state=prepared
    fi
fi
echo "YUDI_HISTORY state=$state"
[ "$action" != check ] || exit 0
command -v fsync >/dev/null 2>&1 || die missing-fsync
case "$action:$state" in
    isolate:isolated|prepare-b547:prepared) persist "$r"; exit 0 ;;
    isolate:exposed)
        persist "$slot/before.conf"
        persist "$slot"
        idle
        identity "$r/active.conf" "$new"
        edge "$slot" "$bad"
        unseen "$held" || die conflict
        mv "$slot" "$held"
        persist "$r"
        edge "$held" "$bad"
        unseen "$slot" || die conflict
        echo YUDI_HISTORY_ISOLATED ;;
    prepare-b547:isolated)
        # Only expose the exact older selection during deliberate Android
        # maintenance. A normal restore must still use the stock selector.
        for part in boot_a recovery_a; do
            [ -b "/dev/block/by-name/$part" ] || die partition
        done
        digest /dev/block/by-name/boot_a 691f9d1764982f967a3b10fdd22fb6bee003abcd0029d0c3cdd7d996227b74a2
        digest /dev/block/by-name/recovery_a 2150dc81f94d494bb4d0fd95113f69c0eb6aa9bc8e9c9a6fc7108a877343c078
        backup=/data/local/tmp/.yudi-joint-ca5ff38e/rollback/recovery.img
        private_dir "$(dirname "$backup")"
        [ -f "$backup" ] && [ ! -L "$backup" ] && [ "$(stat -c %u:%h "$backup")" = 0:1 ] || die backup
        digest "$backup" 5ac36f4cb05fbe63a2de888c6ecb9d8efa13d27fab0a547d5f4a2952089fa901
        src="$r/releases/$(kit "$new")"
        dst="$r/releases/$(kit "$old")"
        sh "$src/start.sh" --check
        sh "$dst/start.sh" --check
        for item in WORK-DISK GRAPHICS MACOS-BUILD guest/yudi-payload.img firmware/trustcache.bin; do
            cmp -s "$src/$item" "$dst/$item" || die "$item"
        done
        stage=$(mktemp -d "$r/.previous-XXXXXXXX")
        trap 'if [ -d "$stage" ]; then rm -f "$stage/before.conf"; rmdir "$stage"; fi' EXIT
        cp -p "$parent/before.conf" "$stage/before.conf"
        edge "$stage" "$old"
        persist "$stage/before.conf"
        persist "$stage"
        idle
        identity "$r/active.conf" "$new"
        edge "$parent" "$old"
        edge "$held" "$bad"
        unseen "$slot" || die conflict
        mv "$stage" "$slot"
        persist "$r"
        edge "$slot" "$old"
        echo YUDI_HISTORY_READY_B547 ;;
    *) die order ;;
esac
