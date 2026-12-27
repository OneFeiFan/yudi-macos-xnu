#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Magisk late_start, only in the explicitly selected OrangeFox variant.
[ -e /data/adb/yudi-macos/.fox-next ] || exit 0
unset ASH_STANDALONE
exec /system/bin/sh "${0%/*}/host.sh"
