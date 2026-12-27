#!/system/bin/sh
# SPDX-License-Identifier: MIT
# No persistent mode, sleep/unlock injection, property changes or service stops.
set -eu
umask 077
r=/data/adb/yudi-macos
mod=/data/adb/modules/yudi.macos.launcher
[ "$(id -u)" = 0 ] && [ "$(readlink -f "$r")" = "$r" ] &&
    [ "$(stat -c '%u:%g:%a' "$r")" = 0:0:700 ] || exit 1
[ -f "$r/.fox-next" ] && [ ! -L "$r/.fox-next" ] || exit 0
# Claim before waiting. Even a killed consumer cannot run its request twice.
dir=$(mktemp -d "$r/.fox-XXXXXXXX")
trap 'rm -f "$dir/request" "$dir/log"; rmdir "$dir"' EXIT
mv "$r/.fox-next" "$dir/request" 2>/dev/null || exit 0
sync
exec >"$dir/log" 2>&1
step=request
mode=unknown
now_boot() {
    read -r up rest < /proc/uptime
    printf '%s\n' "${up%%.*}"
}
finish() {
    code=$?
    printf 'YUDI_FOX mode=%s step=%s status=%s uptime=%s\n' "$mode" "$step" "$code" "$(now_boot)"
    mv -f "$dir/log" "$r/.fox-result"
    rm -f "$dir/request"
    rmdir "$dir"
}
trap finish EXIT
[ "$(stat -c '%u:%g:%a:%h' "$dir/request")" = 0:0:600:1 ]
IFS=' ' read -r proto choice stamp slot sha rest < "$dir/request"
[ "$proto" = YUDI1 ] && [ -z "$rest" ] || exit 1
case "$choice" in probe|desktop) mode=$choice ;; *) exit 1 ;; esac
case "$slot" in _a|_b) ;; *) exit 1 ;; esac
case "$stamp" in 0*|*[!0-9]*) exit 1 ;; esac
case "$sha" in *[!0-9a-f]*) exit 1 ;; esac
[ "${#stamp}" = 10 ] && [ "${#sha}" = 64 ] || exit 1
printf 'YUDI1 %s %s %s %s\n' "$mode" "$stamp" "$slot" "$sha" | cmp -s - "$dir/request"
revision=kit-$(printf '%.16s' "$sha")
release=$r/releases/$revision
step=freshness
fresh() {
    now=$(date +%s)
    [ "$now" -ge "$stamp" ] && [ "$((now-stamp))" -le 300 ] && [ "$(now_boot)" -le 300 ]
}
fresh || exit 1
# init defaults ro.bootmode to "unknown" if the bootloader omitted
# androidboot.mode. Only accept that specific fallback after Android boots.
bootmode=$(getprop ro.bootmode)
printf 'YUDI_BOOT mode=%s slot=%s uptime=%s\n' "$bootmode" "$(getprop ro.boot.slot_suffix)" "$(now_boot)"
case "$bootmode" in
    normal) ;;
    unknown) step=mode; [ -z "$(getprop ro.boot.mode)" ] ;;
    *) step=mode; exit 1 ;;
esac
boot_ok() {
    [ "$(getprop ro.product.device)" = yudi ] && [ "$(getprop ro.boot.slot_suffix)" = "$slot" ] &&
        [ "$(getprop ro.bootmode)" = "$bootmode" ] && [ "$(getprop persist.sys.safemode)" != 1 ] &&
        [ "$(getprop ro.sys.safemode)" != 1 ] && [ ! -e "$mod/disable" ] &&
        [ ! -e "$mod/remove" ] && [ ! -e "$r/.upgrade-pending" ] && [ ! -d /sys/module/xnu ]
}
step=boot
boot_ok || exit 1
unlocked() {
    [ "$(timeout 3 am get-current-user)" = 0 ] &&
        [ "$(timeout 3 am get-started-user-state 0)" = RUNNING_UNLOCKED ]
}
ready() {
    if [ "$bootmode" = unknown ]; then
        step=boot-complete
        [ "$(getprop sys.boot_completed)" = 1 ] || return 1
    fi
    step=unlock
    unlocked || return 1
    for svc in activity package window input display power thermalservice SurfaceFlinger; do
        step=service-$svc
        [ "$(timeout 3 service check "$svc")" = "Service $svc: found" ] || return 1
    done
    step=graphics
    [ -c /dev/kgsl-3d0 ] && [ -c /dev/dma_heap/system ] && [ -r /dev/dma_heap/system ]
}
# The compatibility profile needs an authenticated foreground Android window.
# Wait for its actual dependencies, not for unrelated apps or a fixed delay.
while ! ready; do
    fresh && boot_ok || exit 1
    sleep 2
done
step=selection
exec 9>"$r/.select.lock"
flock -n 0 <&9
boot_ok || exit 1
printf 'revision=%s\nlauncher_sha256=%s\n' "$revision" "$sha" | cmp -s - "$r/active.conf"
sh "$mod/launch.sh" --check "$r"
step=host
[ "$(cat "$release/GRAPHICS")" = b13 ]
report=$(sh "$release/start.sh" --check host) || { printf '%s\n' "$report"; exit 1; }
printf '%s\n' "$report"
printf '%s\n' "$report" | grep -q '^FKI_BUDGET '
printf '%s\n' "$report" | grep -qx YUDI_RELEASE_VERIFIED
consumer=$(printf '%s\n' "$report" | sed -n 's/^YUDI_HOST_READY consumer=//p')
case "$consumer" in com.anland.consumer|com.anland.consumer.yudisafefence) ;; *) exit 1 ;; esac
step=session
boot=$(cat /proc/sys/kernel/random/boot_id)
case "$boot" in ''|*[!a-f0-9-]*) exit 1 ;; esac
tag=zero-diag-fox-$boot
[ "$(printf '%s\n' "$report" | sed -n 's/^YUDI_FOX_SESSION=//p')" = "$tag" ]
disk=$(cat "$release/WORK-DISK")
base=$disk.yudi/visible-ab/$tag
[ ! -e "$base.launcher.status" ]
step=consumer
apk=$(timeout 5 pm path --user 0 "$consumer")
case "$apk" in package:/*) ;; *) exit 1 ;; esac
step=handoff
ready && boot_ok && fresh || exit 1
step=checked
[ "$mode" = desktop ] || exit 0
step=launch
# Keep the selection locked in this process only. No FD leak to long-lived workers.
YUDI_FOX_ONCE=1 sh "$mod/launch.sh" --start "$r" 9>&-
exec 9>&-
. "$mod/frames.sh"
verify_frames
