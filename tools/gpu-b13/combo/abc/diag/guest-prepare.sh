(
set -eu
v=/private/var/tmp/combo-ring-@TAG@
p=/private/var/tmp/@FIXTURE@
test -s "$p/nasa-iss-earth-main10.mp4" || { echo YUDI_PREP_MISSING_media; exit 1; }
file=/Library/GPUBundles/XnuCpuMetal.bundle/Contents/MacOS/XnuCpuMetal
sha=$(/usr/bin/shasum -a 256 "$file" | /usr/bin/awk '{print $1}')
ws=$(/usr/bin/pgrep -x WindowServer)
case "$ws" in ''|*[!0-9]*) echo YUDI_PREP_MISSING_WindowServer;exit 1;;esac
test "$sha" = '@PLUGIN@' || { echo YUDI_PREP_MISSING_plugin;exit 1; }
live=unknown
if test -x /usr/sbin/lsof && /usr/sbin/lsof -nP -a -p "$ws" -d txt -Fn 2>/dev/null | /usr/bin/grep -Fxq "n$file";then live=yes;fi
echo "Y10_INSTALLED pid=$ws sha=$sha live=$live"
test "$(/usr/bin/id -u @LOGIN@)" = "@UID@" || exit 95
umask 022
mkdir -m755 "$v"
@WORKLOAD@
ln -s "$p/nasa-iss-earth-main10.mp4" "$v/nasa-iss-earth-main10.mp4"
test -x "$v/YudiPlayback.app/Contents/MacOS/yudi-video-playback" || { echo YUDI_PREP_MISSING_player; exit 1; }
/bin/sh "$v/runner.sh" prepare
/usr/bin/ruby -c "$v/site.rb" || exit 42
cat >"$v/stop-run" <<'STOP_LOCAL'
#!/bin/sh
v=$(dirname "$0")
/usr/bin/curl --noproxy '*' --max-time 3 -fsS -X POST http://127.0.0.1:18937/stop-run && echo YUDI_STOP_SENT || echo YUDI_STOP_FAILED
for part in before after;do
 if test -s "$v/$part/pid";then /bin/sh "$v/runner.sh" "stop-$part";fi
done
STOP_LOCAL

cat >"$v/geometry" <<'WIN_SH'
/bin/launchctl asuser @UID@ /usr/bin/sudo -u @LOGIN@ /usr/bin/osascript -l JavaScript - $(pgrep -x Safari) <<'WIN'
ObjC.import('AppKit')
ObjC.import('CoreGraphics')
function run(argv){
if(argv.length!==1 || !(+argv[0]>1)) throw Error("ambiguous process")
const pid=+argv[0]
const front=$.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier
const rows=ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(17,0)))
const wins=rows.filter(x=>x.kCGWindowLayer===0 && x.kCGWindowOwnerPID===pid)
const b=wins.length===1?wins[0].kCGWindowBounds:{}
const d=$.NSScreen.mainScreen.frame.size;
return [pid,front,wins.length,wins.length===1?wins[0].kCGWindowNumber:0,b.X||0,b.Y||0,b.Width||0,b.Height||0,d.width,d.height].join(' ')
}
WIN
WIN_SH
cat >"$v/finder-count" <<'FINDER_SH'
/bin/launchctl asuser @UID@ /usr/bin/sudo -u @LOGIN@ /usr/bin/osascript -l JavaScript - "$(pgrep -x Finder)" "$1" <<'FINDER'
ObjC.import('AppKit')
ObjC.import('CoreGraphics')
function run(argv){
const pid=+argv[0]
if(!(pid>1)) throw Error("missing or ambiguous Finder")
const app=$.NSRunningApplication.runningApplicationWithProcessIdentifier(pid)
if (argv[1]==='first') {app.activateWithOptions(2); delay(0.45)}
const front=$.NSWorkspace.sharedWorkspace.frontmostApplication.processIdentifier
const rows=ObjC.deepUnwrap(ObjC.castRefToObject($.CGWindowListCopyWindowInfo(17,0)))
const wins=rows.filter(x=>x.kCGWindowLayer===0 && x.kCGWindowOwnerPID===pid)
return [pid,front,wins.length,...wins.map(w=>w.kCGWindowNumber)].join(' ')
}
FINDER
FINDER_SH
/usr/bin/ruby "$v/site.rb" </dev/null >"$v/loopback.log" 2>/dev/console & echo $! >"$v/loopback.pid"
/usr/bin/ruby "$v/sampler.rb" 1800 </dev/null >/dev/console 2>&1 & echo $! >"$v/sampler.pid"
sleep 1;curl --retry 7 --retry-connrefused --retry-delay 1 -sS --max-time 4 http://127.0.0.1:18937/health;echo YCOMBO_PREP
ls "$v"
kill -0 "$(cat "$v/sampler.pid")" && test -s "$v/runner.sh" && test -s "$v/nasa-iss-earth-main10.mp4" && kill -0 "$(cat "$v/loopback.pid")" && echo YUDI_RUN_READY_combo-ring-@TAG@
)
