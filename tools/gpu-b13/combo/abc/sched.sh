#!/system/bin/sh
set -eu
n=$1
. "/data/local/tmp/yudi-combo-ring-@TAG@/diag/session.sh"
preflight
t=/data/local/tmp/yudi-combo-ring-@TAG@
o=/data/local/tmp/xnu-native-e2e-test/first-fault/combo-ring-@TAG@
cd "$t"
ok() { test ! -e "$o/incident" && test ! -e "$o/guest-fault" && test ! -e "$o/finished"; }
now() { cut -d. -f1 /proc/uptime; }
for j in $(seq 1 150);do ok || exit 6;test -s "run$n.log" && grep -q '^started ' "run$n.log" && break;sleep .5;done
s=$(awk '/^started /{print int($2);exit}' "run$n.log");test "$s" -gt 0
cutat() { while [ "$(now)" -lt $((s+$1)) ];do ok || exit 6;sleep .8;done; }
segment() (
 cutat "$1"
 name=xt-$n-$1
 root=/sys/kernel/tracing/instances/yudi-$name-@TAG@
 test ! -e "$name.trace"
 ids=$(awk '/^m2v_xt9 /{count[$2]++}END{for (pid in count) if (count[pid]>=5)print pid}' "$b.host.log")
 test -n "$ids"
 select1=
 select2=
 for pid in $ids; do
   case "$pid" in ''|*[!0-9]*) exit 5;;esac
   test -r "/proc/$pid/status" && grep -Eq "^PPid:[[:space:]]*$(cat "$b.host.pid")$" "/proc/$pid/status" || continue
   select1="$select1 prev_pid == $pid || next_pid == $pid ||"
   select2="$select2 pid == $pid ||"
 done
 test -n "$select1"
 mkdir "$root"
 trap 'echo 0 >"$root/tracing_on";rmdir "$root"' EXIT
 echo 0 > "$root/tracing_on"
 echo 4096 > "$root/buffer_size_kb"
 echo mono > "$root/trace_clock"
 echo "$select1" |sed 's/ ||$//' >"$root/events/sched/sched_switch/filter"
 echo "$select2" |sed 's/ ||$//' >"$root/events/sched/sched_wakeup/filter"
 for ev in sched_switch sched_wakeup;do echo 1 > "$root/events/sched/$ev/enable";done
 echo 1 >"$root/tracing_on"
 echo "begin $(cut -d' ' -f1 /proc/uptime) $name $select2" |tee "$name.ready"
 cutat "$2"
 echo 0 >"$root/tracing_on"
 echo "end $(cut -d' ' -f1 /proc/uptime) $name" |tee -a "$name.ready"
 sed -E 's/prev_comm=.* prev_pid=/prev_pid=/;s/next_comm=.* next_pid=/next_pid=/;s/sched_wakeup: .*pid=/sched_wakeup: pid=/' "$root/trace" >"$name.trace"
 head -4 "$name.trace"
)
case "$n" in
240) segment 17 34; segment 90 108; segment 176 193;;
90) segment 53 72;;
esac
