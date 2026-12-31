#!/bin/sh
# SPDX-License-Identifier: MIT
# 26B123 hosted guest only. Run in single-user mode before the first
# desktop boot on a new disk which has no com.apple.watchdogd override.
set -eu
test "$(id -u)" = 0
test "$(sw_vers -buildVersion)" = 26B123
/sbin/mount | grep -q ' on /System/Volumes/Data '
dir=/private/var/db/com.apple.xpc.launchd
src=$dir/disabled.plist
test -f "$src" && test ! -L "$src" && test "$(stat -f '%u:%g:%Lp:%l' "$src")" = '0:0:644:1' || exit 2
/usr/bin/plutil -lint "$src"
if /usr/libexec/PlistBuddy -c 'Print :com.apple.watchdogd' "$src" >/dev/null 2>&1; then exit 3; fi
before=$(shasum -a 256 "$src" | cut -d' ' -f1)
temp=$(mktemp "$dir/.yudi-prepare.XXXXXX")
cp -p "$src" "$temp"
/usr/libexec/PlistBuddy -c 'Add :com.apple.watchdogd bool true' "$temp"
test "$(/usr/libexec/PlistBuddy -c 'Print :com.apple.watchdogd' "$temp")" = true
/usr/bin/plutil -lint "$temp"
test "$(stat -f '%u:%g:%Lp' "$temp")" = '0:0:644'
test "$(shasum -a 256 "$src"|cut -d' ' -f1)" = "$before"
mv -f "$temp" "$src"
sync
echo "YUDI_WATCHDOGD_CFG previous=absent sha=$before applied=$(/usr/libexec/PlistBuddy -c 'Print :com.apple.watchdogd' "$src")"
