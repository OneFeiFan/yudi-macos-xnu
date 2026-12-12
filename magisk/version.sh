#!/system/bin/sh
# Read only the identity of the live kit, falling back to the selected kit.
set -eu
r=/data/adb/yudi-macos
sed -n 's/^version=//p' /data/adb/modules/yudi.macos.launcher/module.prop
if test -e "$r/.upgrade-pending"; then echo pending; exit 0; fi
if test -e /sys/module/xnu/parameters/disk; then
    base=$(cat /sys/module/firmware_class/parameters/path)
    dir=${base%/firmware}
    label=live
elif test -f "$r/active.conf"; then
    dir="$r/releases/$(sed -n 's/^revision=//p' "$r/active.conf")"
    label=selected
else
    echo none; exit 0
fi
echo "$label"
printf '%s\n' "$dir" | grep -Eq '^/data/adb/yudi-macos/releases/kit-[a-f0-9]{16}$' || exit 0
test "$(readlink -f "$dir")" = "$dir" || exit 0
test -f "$dir/INSTALLER-REVISION" && head -c 41 "$dir/INSTALLER-REVISION" || true
