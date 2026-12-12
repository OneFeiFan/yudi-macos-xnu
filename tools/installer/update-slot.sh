#!/system/bin/sh
# Serialize manual module launch selection and retain the exact previous default.
set -eu
umask 077
test "$#" = 4
mode=$1
sha=$2
old=$3
txn=$4
for digest in "$sha" "$old"; do
    case "$digest" in *[!a-f0-9]*) exit 2;; esac
    test "${#digest}" = 64
done
case "$txn" in *[!a-f0-9]*) exit 2;; esac
test "${#txn}" = 20
r=/data/adb/yudi-macos
test "$(id -u)" = 0
test "$(readlink -f "$r")" = "$r"
test "$(stat -c %u:%g:%a "$r")" = 0:0:700
exec 9>"$r/.select.lock"
flock -n 0 <&9
new=kit-$(printf %.16s "$sha")
previous=kit-$(printf %.16s "$old")
p="$r/.upgrade-pending"
done_dir="$r/upgrade-$txn"
active="$r/active.conf"
test ! -L "$active"
test ! -L "$p"
test ! -L "$done_dir"
test "$previous" != "$new"
for rev in "$previous" "$new";do
    folder="$r/releases/$rev"
    test "$(readlink -f "$folder")" = "$folder"
    test "$(stat -c %u:%g:%a "$folder")" = 0:0:700
    expected=$sha
    if [ "$rev" = "$previous" ]; then expected=$old; fi
    if [ "$rev" = "$new" ] && { [ "$mode" = undo ] || [ "$mode" = reverse ]; }; then continue; fi
    test "$(sha256sum "$folder/start.sh" | cut -d' ' -f1)" = "$expected"
    sh "$folder/start.sh" --check >/dev/null
done
disk=$(cat "$r/releases/$previous/WORK-DISK")
test "$disk" = "$(cat "$r/releases/$new/WORK-DISK")"
match() {
    test "$(cat "$1/id")" = "$txn $old $sha"
}
idle() { test ! -d /sys/module/xnu; }
hold() {
    idle
    if [ -d "$p" ]; then match "$p"; return; fi
    if [ -d "$done_dir" ]; then
        test "$mode" = reverse
        match "$done_dir"
        cmp -s "$done_dir/new" "$active"
        mv "$done_dir" "$p"
    else
        test "$mode" = hold
        tmp=$(mktemp -d "$r/.upgrade-XXXXXXXX")
        printf '%s %s %s\n' "$txn" "$old" "$sha" >"$tmp/id"
        printf 'revision=%s\nlauncher_sha256=%s\n' "$new" "$sha" >"$tmp/new"
        if [ -e "$active" ]; then
            test -f "$active"
            test "$(stat -c %u:%g:%a "$active")" = 0:0:600
            cp -p "$active" "$tmp/before"
        else
            touch "$tmp/no-default"
        fi
        mv "$tmp" "$p"
    fi
}
case "$mode" in
    hold|reverse)
        hold
        # Earlier modules do not check the pending marker. Park their default.
        if [ -e "$active" ]; then
            cmp -s "$active" "$p/new" || cmp -s "$active" "$p/before"
            mv "$active" "$p/parked"
        fi
        ;;
    commit)
        test ! -e "$done_dir"
        match "$p"
        test "$(cat /sys/module/xnu/parameters/disk)" = "$disk"
        test "$(cat /sys/module/firmware_class/parameters/path)" = "$r/releases/$new/firmware"
        if test -e "$active"; then cmp -s "$active" "$p/new"; fi
        cp -p "$p/new" "$p/next"
        mv "$p/next" "$active"
        mv "$p" "$done_dir"
        ;;
    undo)
        idle
        match "$p"
        test ! -e "$active"
        if [ ! -f "$p/no-default" ]; then
            cp -p "$p/before" "$p/restore"
            mv "$p/restore" "$active"
        fi
        test ! -e "$done_dir-restored"
        mv "$p" "$done_dir-restored"
        ;;
    *) exit 2 ;;
esac
echo "YUDI_SLOT_OK $mode $txn"
