#!/system/bin/sh
# SPDX-License-Identifier: MIT
# OrangeFox invokes this entry after its own checks and display handoff.
set -eu
r=/data/adb/yudi-native
case "$#:${1:-}" in 1:check|1:run) ;; *) exit 2 ;; esac
test "$(readlink -f "$r")" = "$r"
sh /system/bin/yudi-launch.sh --check "$r"
revision=$(sed -n 's/^revision=//p' "$r/active.conf")
slot=$r/releases/$revision
sh "$slot/start.sh" --check
exec sh "$slot/rec/yudi-recovery.sh" "$1"
