#!/bin/sh
# SPDX-License-Identifier: MIT
# 26B123 guest, single-user mode with Data mounted. Only accept a fixed
# desktop status request and the exact shutdown line sent by yudi-stop.sh.
set -eu
test "$(id -u)" = 0
test "$(sw_vers -buildVersion)" = 26B123
/sbin/mount | grep -q ' on /System/Volumes/Data '
dir=/Library/LaunchDaemons
dst=$dir/org.yudi.rec-power.plist
test -d "$dir" && test ! -L "$dir" || exit 1
for file in "$dst" "$dir/xnulinux.shell.plist"; do
    test ! -e "$file" && test ! -L "$file" || exit 1
done
umask 077
tmp=$(mktemp "$dir/.rec-power.XXXXXXXX")
trap 'rm -f "$tmp"' EXIT
cat >"$tmp" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<plist version="1.0">
<dict>
    <key>Label</key><string>org.yudi.rec-power</string>
    <key>RunAtLoad</key><true/>
    <key>StandardInPath</key><string>/dev/console</string>
    <key>StandardOutPath</key><string>/dev/console</string>
    <key>StandardErrorPath</key><string>/dev/console</string>
    <key>ProgramArguments</key>
    <array>
        <string>/bin/sh</string>
        <string>-c</string>
        <string><![CDATA[
PATH=/bin:/usr/bin:/sbin:/usr/sbin
export PATH
echo YUDI_REC_POWER_READY
while IFS= read -r line; do
    case "$line" in
        '/bin/sync && /sbin/shutdown -h now')
            /bin/sync && /sbin/shutdown -h now
            ;;
        YUDI_DESKTOP_CHECK)
            echo "YUDI_DESKTOP_BUILD $(sw_vers -buildVersion) console_uid=$(stat -f %u /dev/console)"
            for name in WindowServer loginwindow Finder Dock SystemUIServer; do
                echo "YUDI_DESKTOP_PROC $name=$(pgrep -x "$name" | paste -sd, -)"
            done
            pid=$(pgrep -x WindowServer | head -1)
            if test -n "$pid"; then
                /usr/sbin/lsof -p "$pid" 2>/dev/null |
                    awk '/TurnipMetal|libAdrenoCompiler/ { print "YUDI_DESKTOP_LIB", $NF }' | head -4
            fi
            echo YUDI_DESKTOP_DONE
            ;;
    esac
done
]]></string>
    </array>
</dict>
</plist>
PLIST
/usr/bin/plutil -lint "$tmp"
chown root:wheel "$tmp"
chmod 644 "$tmp"
ln "$tmp" "$dst"
echo YUDI_REC_POWER_INSTALLED
