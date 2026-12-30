#!/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# Guest console actions. No lock or unlock is initiated by this script.
set -eu
umask 022
w=$(cd "$(dirname "$0")" && pwd)
cd "$w"
assets=$(cat assets)
player="$w/YudiPlayback.app/Contents/MacOS/yudi-video-playback"
video="$assets/nasa-iss-earth-main10.mp4"
login=$(/usr/bin/stat -f %Su /dev/console)
uid=$(id -u "$login")
test "$uid" -ge 501
test "$(stat -f %u "$w")" = 0
gui() { /bin/launchctl asuser "$uid" /usr/bin/sudo -u "$login" "$@"; }
case "$1" in
prepare)
 test -x "$player" && test -s "$video" || exit 1
 /usr/bin/codesign --verify --strict --deep "$w/YudiPlayback.app"
 /usr/bin/shasum -a 256 -c checks
 test ! -e server.pid
 /usr/bin/ruby -c "$w/site.rb"
 gui /bin/sh -c 'echo $$; exec /usr/bin/ruby "$1"' loopback "$w/site.rb" >server.log 2>&1 </dev/null &
 echo $! >server.pid
 for n in 1 2 3 4 5 6 7 8; do
  sleep 1
  if grep -qx YUDI_SAFARI150_LOOPBACK_READY server.log; then
   /usr/bin/curl --noproxy '*' -fsS --max-time 3 http://127.0.0.1:18937/health | grep -qx YUDI_SAFARI150_LOOPBACK_OK
   printf 'YUDI_COMBO_ASSETS_READY uid=%s\n' "$uid"
   exit 0
  fi
 done
 tail -4 server.log
 exit 1
 ;;
open240|open90)
 seconds=${1#open}
 gui /usr/bin/open -a Safari "http://127.0.0.1:18937/stress.html?seconds=$seconds&load=150&seed=20261202&beacon=/metrics&run=${w##*/}"
 ;;
geometry)
 gui /usr/bin/osascript -l JavaScript -e 'ObjC.import("AppKit");ObjC.import("CoreGraphics");let front=$.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier;let w=ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(17,0))).filter(x=>x.kCGWindowLayer===0&&x.kCGWindowOwnerName==="Safari");JSON.stringify([front,w.map(x=>[x.kCGWindowOwnerPID,x.kCGWindowNumber,x.kCGWindowBounds])])'
 ;;
browser|browser-post|windows|enlarge|resize|minimize|restore|close)
 gui /usr/bin/osascript "$w/windows.applescript" "$1" "$w"
 ;;
video-before|video-after)
 label=${1#video-}
 mkdir "$label"
 chown "$uid" "$label"
 gui /bin/sh -c 'echo $$ > "$1/pid"; exec "$2" "$3" --observe-output --log "$1/playback.log"' yudi "$w/$label" "$player" "$video" >"$w/$label-launch.log" 2>&1 </dev/null &
 printf 'YUDI_COMBO_VIDEO_START label=%s\n' "$label"
 ;;
progress-before|progress-after)
 label=${1#progress-}
 for f in "$w/$label/playback.log" "$w/$label-launch.log"; do
  test ! -s "$f" || tail -n 7 "$f" | sed "s/^/YUDI_COMBO_PLAYBACK $label /"
 done
 ;;
stop)
 /usr/bin/curl --noproxy '*' -fsS --max-time 3 -X POST http://127.0.0.1:18937/stop-run
 for label in before after; do
  if test -s "$w/$label/pid"; then
   p=$(cat "$w/$label/pid")
   case "$p" in ''|0*|*[!0-9]*) exit 1 ;; esac
   if /bin/ps -p "$p" -o command= | grep -Fq -- "$w/$label/playback.log"; then /bin/kill -TERM "$p"; fi
  fi
 done
 ;;
metrics)
 tail -n 8 server.log
 ;;
*) exit 2;;
esac
