set -eu
. /data/local/tmp/yudi-combo-ring-@TAG@/diag/session.sh
preflight
first=$(head -1 "$t/fd.log" | cut -d' ' -f1)
now(){ cut -d. -f1 /proc/uptime; }
healthy(){ test ! -e "$out/incident" && test ! -e "$out/guest-fault" && test ! -e "$out/finished" && test "$(cat /sys/module/xnu/parameters/input_in)" = "$E/input" || exit 42; }
at(){ while [ $(now) -lt $((start+$1)) ];do healthy;sleep .8;done; healthy; echo "$(now) $*"; }
snap(){ healthy; screencap -p "$t/$1.png"; dumpsys SurfaceFlinger --latency "$(cat "$t/layer.name")" > "$t/$1.latency"; }
phase(){ healthy;sh "$cap" phase "$run" "$1" "$2"; }
fail_target(){
    echo "TEST_TARGET_INVALID $*" >&2
    healthy
    sh "$cap" guest-fault "$run" "TEST_TARGET_INVALID $*"
    exit 43
}
send_guest(){
    healthy
    printf '%s\n' "$1" | YUDI_GPU_DIAG_CONSOLE="$E/console" sh "$q/collect-gpu-guest-incident.sh" console-send "$run" || fail_target send
}
play(){ send_guest "cd /private/var/tmp/$run && /bin/sh runner.sh $1-after"; }
for k in $(seq 1 135);do
  healthy
  start=$(awk -v s="$first" '/darwin console: YD_MET 90 start running /{sub(/^\[ */,"");if($1+0>s){print int($1);exit}}' "$t/host-during.log")
  if test -n "$start";then break;fi
  sleep 1
done
test -n "$start" || { sh "$cap" guest-fault "$run" "TEST_TARGET_INVALID missing start"; exit 43; }
echo started "$start"
phase safari-first-frame active
at 6;phase safari-live active; snap webgl90

at 12;phase video-after active;play video
at 22;snap video-after;play progress
at 49;play progress;phase post-video active
at 69;snap restored90
at 92
for n in $(seq 1 30);do
    healthy
    if grep -q '^90 observed ' "$t/page-watch.log"; then break; fi
    sleep .5
done
grep -q '^90 observed ' "$t/page-watch.log" || fail_target missing_90_receipt
cat "$t/page-watch.log";tail -1 "$t/fd.log"
