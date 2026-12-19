set -eu
. /data/local/tmp/yudi-combo-ring-@TAG@/diag/session.sh
preflight
test ! -e "$t/action.time"
. "$q/host-roundtrip.sh"
check_finder(){
 local stamp="FC_${run}_$1" line x
 test ! -e "$out/incident" && test ! -e "$out/guest-fault" && test ! -e "$out/finished" || exit 42
 printf 'echo %s $(/bin/sh /private/var/tmp/%s/finder-count %s)\n' "$stamp" "$run" "$1" |
   sh "$q/collect-gpu-guest-incident.sh" console-send "$run" || exit 95
 for x in $(seq 1 50);do
   test ! -e "$out/incident" && test ! -e "$out/guest-fault" && test ! -e "$out/finished" || exit 42
   line=$(grep -aF "darwin console: $stamp " "$t/host-during.log" |tail -1)
   if test -n "$line"; then
     set -- ${line#*"$stamp "}
     echo "$stamp $*"
     test "$#" -ge 3 && test "$1" = "$2" && test "$1" -gt 1 && test "$#" -eq "$((3+$3))" || exit 95
     if test -n "${finder_pid:-}";then test "$1" = "$finder_pid" || exit 95;fi
     finder_pid=$1; count=$3
     return 0
   fi
   sleep .2
 done
 exit 95
}
check_finder first
test "$count" -le 4 || exit 95
start_host_trace finder || exit 96
trap 'touch "$t/offset.stop" "$t/finder.stop"' EXIT
: > "$t/finder.time"
if [ ! -s "$t/usage.pid" ]; then nohup setsid sh "$q/usage.sh" </dev/null >"$t/usage.err" 2>&1 & echo $! >"$t/usage.pid"; fi
(while [ ! -e "$out/finished" ] && [ ! -e "$t/offset.stop" ];do echo "$(cut -d' ' -f1 /proc/uptime) $(stat -c%s "$b.host.log")";sleep .14;done) >"$t/offsets" & opid=$!
sleep .65
if test "$count" -lt 4; then sh "$cap" phase "$run" finder-open active; fi
cat /proc/uptime > "$t/action.time"
for j in 1 2 3 4;do
 test "$count" -lt 4 || break
 expected=$((count+1))
 test ! -e "$out/incident" && test ! -e "$out/guest-fault" && test ! -e "$out/finished" || break
 test "$(cat /sys/module/xnu/parameters/input_in)" = "$E/input"
 cat /proc/uptime >>"$t/finder.time"
 printf '%s' 'AQB9AAEAAAABADEAAQAAAAAAAAAAAAAAAQAxAAAAAAABAH0AAAAAAAAAAAAAAAAA' |base64 -d >> "$E/input"

 sleep 1.5
 for attempt in 1 2 3 4 5;do
    check_finder "after${j}try${attempt}"
    test "$count" = "$expected" && break
    test "$count" -eq "$((expected-1))" || exit 95
    sleep .52
 done
 test "$count" = "$expected" || exit 95
 sleep .45
done
for j in $(seq 1 16);do test ! -e "$out/incident" && test ! -e "$out/guest-fault" && test ! -e "$out/finished" || break;sleep .25;done
touch "$t/offset.stop" "$t/finder.stop";wait "$opid";wait "$tracepid" || exit 97; grep -q TRACE_END "$t/finder.trace-status" || exit 98; head -3 "$t/finder.trace"; cat "$t/finder.time";tail -2 "$t/fd.log"
if test -f "$out/guest-fault" || test -e "$out/incident";then
for x in incident guest-fault finished;do if test -e "$out/$x";then echo "$x";head -c 240 "$out/$x";echo;fi;done;grep -E ' guest-fault ' "$out/guest-events.log" |cut -c1-260|head -1;tail -1 "$b.frames.csv";cat "$out/phase";cat /proc/uptime
else
test "$count" = 4 || exit 95; sh "$cap" phase "$run" finder-idle idle;tail -2 "$b.frames.csv";tail -3 "$out/guest-events.log" |cut -c1-196
fi
