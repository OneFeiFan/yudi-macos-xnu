#!/system/bin/sh
# Run on a stopped guest. Preserve a separate original selection for each kit.
set -eu
umask 077
reviewed=
case "$#:$1" in
    2:select|2:restore) mode=$1 ;;
    3:restore-reviewed)
        mode=restore
        reviewed=$3
        case "$reviewed" in *[!0-9a-f]*) exit 2;; esac
        test "${#reviewed}" = 64
        test "$(printf '%.16s' "$reviewed")" != "$(printf '%.16s' "$2")" ;;
    *) exit 2 ;;
esac
sha=$2
case "$sha" in *[!0-9a-f]*) exit 2;; esac
test "${#sha}" = 64
test ! -d /sys/module/xnu
r=/data/adb/yudi-macos
check=/data/adb/modules/yudi.macos.launcher/launch.sh
rec=0
if command -v getprop >/dev/null && [ "$(getprop init.svc.recovery)" = running ]; then
    test "$(getprop ro.product.device)" = yudi
    test "$(getprop twrp.user.0.decrypt)" = 1
    check=/system/bin/yudi-launch.sh
    rec=1
fi
if [ -n "$reviewed" ]; then test "$rec" = 1; fi
test -f "$check" && test ! -L "$check" || exit 1
test "$(id -u)" = 0
test "$(readlink -f "$r")" = "$r"
test "$(stat -c '%u:%g:%a' "$r")" = 0:0:700
test ! -L "$r/.select.lock"
if [ -e "$r/.select.lock" ]; then
    test -f "$r/.select.lock"
    test "$(stat -c %h "$r/.select.lock")" = 1
fi
exec 9>>"$r/.select.lock"
flock -n 0 <&9
test ! -e "$r/.fox-next" && test ! -L "$r/.fox-next" || { echo "Resolve pending Android boot first" >&2; exit 1; }
test ! -e "$r/.upgrade-pending" && test ! -L "$r/.upgrade-pending" || { echo "Resolve pending upgrade first" >&2; exit 1; }
# Recheck after taking the same lock used by yudi-recovery.sh.
test ! -d /sys/module/xnu
if [ "$rec" = 1 ]; then
    for node in /tmp/yudi-recovery-live /sys/module/yudi_dma16 /sys/module/yudi_scanout; do
        test ! -e "$node" && test ! -L "$node" || exit 1
    done
fi
rev=kit-$(printf '%.16s' "$sha")
slot="$r/selection-$rev"
active="$r/active.conf"
test ! -L "$active"
release="$r/releases/$rev"
tmp=$(mktemp -d "$r/.selection-XXXXXXXX")
cleanup() {
    rm -f "$tmp/new" "$tmp/current" "$tmp/saved" "$tmp/rejected" "$tmp/removed" "$tmp/bound"
    for sub in restored failed fallback; do
        if [ -d "$tmp/$sub" ] && [ ! -L "$tmp/$sub" ]; then
            rm -f "$tmp/$sub/before.conf" "$tmp/$sub/no-default"
            rmdir "$tmp/$sub" || :
        fi
    done
    rmdir "$tmp" || :
}
trap cleanup EXIT
check_recovery() {
    report=$(sh "$1/start.sh" --check recovery)
    printf '%s\n' "$report" | grep -qx 'YUDI_RECOVERY_READY=1'
    printf '%s\n' "$report" | grep -qx 'YUDI_RELEASE_VERIFIED'
}
# A REC selection does not change disk contents. Changing guest applications or
# switching work disks requires the corresponding installer transaction.
check_previous() {
    conf=$1
    test -f "$conf" && test ! -L "$conf" || exit 1
    old=$(sed -n 's/^launcher_sha256=//p' "$conf")
    case "$old" in *[!0-9a-f]*) exit 1;; esac
    test "${#old}" = 64
    if [ -n "$reviewed" ]; then test "$old" = "$reviewed"; fi
    previous=kit-$(printf '%.16s' "$old")
    printf 'revision=%s\nlauncher_sha256=%s\n' "$previous" "$old" >"$tmp/bound"
    cmp -s "$tmp/bound" "$conf"
    prior="$r/releases/$previous"
    test "$(readlink -f "$prior")" = "$prior"
    test "$(stat -c '%u:%g:%a' "$prior")" = 0:0:700
    test -f "$prior/start.sh" && test ! -L "$prior/start.sh" || exit 1
    test "$(sha256sum "$prior/start.sh" | cut -d ' ' -f1)" = "$old"
    if [ "$mode" = restore ]; then
        # Validate the destination on this ramdisk before publication.
        check_recovery "$prior"
    else
        # The previous kit may need its own older ramdisk when restored.
        sh "$prior/start.sh" --check
    fi
    for item in WORK-DISK GRAPHICS MACOS-BUILD guest/yudi-payload.img firmware/trustcache.bin; do
        cmp -s "$release/$item" "$prior/$item" || {
            echo "YUDI_REC_SELECTION_CONFLICT $item" >&2
            exit 1
        }
    done
}
printf 'revision=%s\nlauncher_sha256=%s\n' "$rev" "$sha" >"$tmp/new"
if [ -e "$active" ]; then
    test -f "$active"
    cp -p "$active" "$tmp/current"
fi
case "$mode" in
select)
    test "$(readlink -f "$release")" = "$release"
    test "$(stat -c '%u:%g:%a' "$release")" = 0:0:700
    test -f "$release/start.sh" && test ! -L "$release/start.sh" || exit 1
    test "$(sha256sum "$release/start.sh" | cut -d ' ' -f1)" = "$sha"
    if [ "$rec" = 1 ] || [ -f "$release/REC-INPUT.sha256" ]; then
        # Staging can happen anywhere. Selecting this release needs a matching
        # live ramdisk, a stopped guest and the original work disk.
        check_recovery "$release"
    else
        sh "$release/start.sh" --check
    fi
    if test -f "$active"; then
        sh "$check" --check "$r"
        if cmp -s "$active" "$tmp/new"; then echo YUDI_ALREADY_SELECTED; exit 0; fi
        if [ "$rec" = 1 ]; then check_previous "$active"; fi
    fi
    # Publish the entire fallback before switching. After an interruption
    # only reuse the exact fallback for the still-active version.
    if [ -e "$slot" ] || [ -L "$slot" ]; then
        test "$(readlink -f "$slot")" = "$slot"
        test "$(stat -c '%u:%g:%a' "$slot")" = 0:0:700
        if [ -f "$active" ]; then
            test ! -e "$slot/no-default" && test ! -L "$slot/no-default" || exit 1
            test -f "$slot/before.conf" && test ! -L "$slot/before.conf" || exit 1
            cmp -s "$active" "$slot/before.conf"
        else
            test -f "$slot/no-default" && test ! -L "$slot/no-default" || exit 1
            test ! -e "$slot/before.conf" && test ! -L "$slot/before.conf" || exit 1
        fi
    else
        mkdir -m 700 "$tmp/fallback"
        if test -f "$active"; then cp -p "$active" "$tmp/fallback/before.conf"; else touch "$tmp/fallback/no-default"; fi
        mv "$tmp/fallback" "$slot"
    fi
    mv "$tmp/new" "$active"
    ;;
restore)
    test "$(readlink -f "$slot")" = "$slot"
    test "$(stat -c '%u:%g:%a' "$slot")" = 0:0:700
    test ! -L "$slot/no-default" && test ! -L "$slot/before.conf" || exit 1
    if [ -n "$reviewed" ]; then
        # A swipe authorizes only the exact pair shown, never unselection or
        # transaction cleanup. Revalidate both under the launch lock.
        test ! -e "$slot/no-default"
        for file in "$active" "$slot/before.conf"; do
            test -f "$file" && test ! -L "$file" || exit 1
            test "$(stat -c '%u:%g:%a:%h' "$file")" = 0:0:600:1
        done
        cmp -s "$active" "$tmp/new"
        sh "$check" --check "$r"
        sh "$release/start.sh" --check
    fi
    # An interrupted restore can have published the old selection already.
    # Retire its record only when the exact saved state is present.
    if ! cmp -s "$active" "$tmp/new"; then
        if [ -f "$slot/before.conf" ] && [ ! -e "$slot/no-default" ] && cmp -s "$active" "$slot/before.conf"; then
            sh "$check" --check "$r"
            if [ "$rec" = 1 ]; then check_previous "$slot/before.conf"; fi
        elif [ ! -e "$active" ] && [ -f "$slot/no-default" ] && [ ! -e "$slot/before.conf" ]; then
            :
        else
            exit 1
        fi
        mv "$slot" "$tmp/restored"
        echo "YUDI_SELECTION_OK restore $rev"
        exit 0
    fi
    if test -f "$slot/no-default"; then
        test ! -e "$slot/before.conf"
        mv "$active" "$tmp/removed"
        mv "$slot" "$tmp/restored"
        echo YUDI_INITIAL_STATE_RESTORED
        exit 0
    fi
    test -f "$slot/before.conf"
    if [ "$rec" = 1 ]; then check_previous "$slot/before.conf"; fi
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
