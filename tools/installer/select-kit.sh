#!/system/bin/sh
# Run on a stopped guest. Preserve a separate original selection for each kit.
set -eu
umask 077
test "$#" = 2
mode=$1
sha=$2
case "$sha" in *[!0-9a-f]*) exit 2;; esac
test "${#sha}" = 64
test ! -d /sys/module/xnu
r=/data/adb/yudi-macos
check=/data/adb/modules/yudi.macos.launcher/launch.sh
test -f "$check"
test "$(id -u)" = 0
test "$(readlink -f "$r")" = "$r"
test "$(stat -c '%u:%g:%a' "$r")" = 0:0:700
exec 9>"$r/.select.lock"
flock -n 0 <&9
test ! -e "$r/.upgrade-pending" || { echo "Resolve pending upgrade first" >&2; exit 1; }
rev=kit-$(printf '%.16s' "$sha")
slot="$r/selection-$rev"
active="$r/active.conf"
test ! -L "$active"
tmp=$(mktemp -d "$r/.selection-XXXXXXXX")
printf 'revision=%s\nlauncher_sha256=%s\n' "$rev" "$sha" >"$tmp/new"
if [ -e "$active" ]; then
    test -f "$active"
    cp -p "$active" "$tmp/current"
fi
case "$mode" in
select)
    release="$r/releases/$rev"
    test "$(readlink -f "$release")" = "$release"
    test "$(stat -c '%u:%g:%a' "$release")" = 0:0:700
    test "$(sha256sum "$release/start.sh" | cut -d ' ' -f1)" = "$sha"
    sh "$release/start.sh" --check
    if test -f "$active"; then
        sh "$check" --check "$r"
        if cmp -s "$active" "$tmp/new"; then echo YUDI_ALREADY_SELECTED; exit 0; fi
    fi
    mkdir -m 700 "$slot"
    if test -f "$active"; then cp -p "$active" "$slot/before.conf"; else touch "$slot/no-default"; fi
    mv "$tmp/new" "$active"
    ;;
restore)
    test "$(readlink -f "$slot")" = "$slot"
    test "$(stat -c '%u:%g:%a' "$slot")" = 0:0:700
    cmp -s "$active" "$tmp/new"
    if test -f "$slot/no-default"; then
        mv "$active" "$tmp/removed"
        mv "$slot" "$tmp/restored"
        echo YUDI_INITIAL_STATE_RESTORED
        exit 0
    fi
    cp -p "$slot/before.conf" "$tmp/saved"
    mv "$tmp/saved" "$active"
    ;;
*) exit 2;;
esac
if ! sh "$check" --check "$r"; then
    if test -f "$tmp/current"; then mv "$tmp/current" "$active"; else mv "$active" "$tmp/rejected"; fi
    if test "$mode" = select; then mv "$slot" "$tmp/failed"; fi
    exit 1
fi
if test "$mode" = restore; then mv "$slot" "$tmp/restored"; fi
echo "YUDI_SELECTION_OK $mode $rev"
