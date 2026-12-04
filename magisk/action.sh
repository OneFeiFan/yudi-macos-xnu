#!/system/bin/sh
# SPDX-License-Identifier: MIT
set -eu

module_dir=${0%/*}
device=$(getprop ro.product.device)
if [ "$device" != yudi ]; then
    printf 'Expected yudi, found %s.\n' "$device" >&2
    exit 1
fi
unset ASH_STANDALONE
exec /system/bin/sh "$module_dir/launch.sh" --start /data/adb/yudi-macos
