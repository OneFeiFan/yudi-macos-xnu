#!/system/bin/sh
set -eu
umask 077
t=/data/local/tmp/yudi-combo-ring-@TAG@
q=$t/diag
r=combo-ring-@TAG@
o=/data/local/tmp/xnu-native-e2e-test/first-fault/$r
s=@DISK@.yudi
b=$s/visible-ab/@SESSION@
test "$(id -u)" = 0 && test "$(getprop ro.product.device)" = yudi || exit 91
(cd "$q" && sha256sum -c manifest >/dev/null)
wake_lock() {
    printf '\001\000\052\000\001\000\000\000\000\000\000\000\000\000\000\000\001\000\052\000\000\000\000\000\000\000\000\000\000\000\000\000' >> "$s/input"; sleep .16
}
case "$1" in
arm)
sh "$q/setup.sh" bind
sh "$q/setup.sh" arm >"$t/arm-status.log" 2>&1 || { tail -18 "$t/arm-status.log"; exit 2; }
cat "$t/arm-status.log"|tail -25;head -10 "$o/pixel-preflight/status.log"
nohup setsid sh "$q/vcpu.sh" </dev/null > "$t/vcpu.log" 2>"$t/vcpu.err" & echo $! > "$t/vcpu.pid"
sleep 2
head -4 "$t/vcpu.log";cat "$t/vcpu.err"
trd=/sys/kernel/tracing/instances/yudi-first-fault-$r
awk '/adreno_cmdbatch_submitted:/{s++} /adreno_cmdbatch_retired:/{r++} /irq_handler_entry:/{i++} END{print "KGSL",s,r,"IRQ",i}' "$trd/trace"
tail -1 "$o/samples.log"

test -s "$t/vcpu.log" && test ! -s "$t/vcpu.err"
test -s "$o/pools.log" && test -s "$o/samples.log"
for check in kgsl_issueibcmds adreno_cmdbatch_submitted adreno_cmdbatch_retired adreno_gpu_fault kgsl_mmu_pagefault adreno_preempt_trigger adreno_preempt_done kgsl_gen7_irq_status irq_handler_entry irq_handler_exit sched_process_exit; do
    grep -q "^enabled .*/$check " "$o/probes.log" || { echo "no probe $check";exit 94; }
done
awk '/adreno_cmdbatch_submitted:/{s++} /adreno_cmdbatch_retired:/{r++} /irq_handler_entry:/{i++} END{exit !(s>0 && r>0 && i>0)}' "$trd/trace" || { echo 'No healthy KGSL/IRQ samples yet. Check the active trace before launch.'; exit 94; }

;;
probe-check)
trd=/sys/kernel/tracing/instances/yudi-first-fault-$r
( . "$q/session.sh"; preflight )
test -s "$t/vcpu.log" && test ! -s "$t/vcpu.err"
test -s "$o/pools.log" && test -s "$o/samples.log"
for check in kgsl_issueibcmds adreno_cmdbatch_submitted adreno_cmdbatch_retired adreno_gpu_fault kgsl_mmu_pagefault adreno_preempt_trigger adreno_preempt_done kgsl_gen7_irq_status irq_handler_entry irq_handler_exit sched_process_exit; do
    grep -q "^enabled .*/$check " "$o/probes.log" || { echo "no probe $check";exit 94; }
done
awk '/adreno_cmdbatch_submitted:/{s++} /adreno_cmdbatch_retired:/{r++} /irq_handler_entry:/{i++} END{exit !(s>0 && r>0 && i>0)}' "$trd/trace" || { echo 'No healthy KGSL/IRQ samples yet. Check the active trace before launch.'; exit 94; }

;;
status)
set +e;cat /proc/uptime;cat "$o/phase";tail -1 "$o/samples.log";tail -1 "$t/fd.log";for i in incident guest-fault finished;do if test -e "$o/$i";then echo "$i"; head -c 120 "$o/$i";fi;done;tail -3 "$t/run240.log" 2>/dev/null|cut -c1-135;tail -2 "$t/run90.log" 2>/dev/null|cut -c1-140; tail -2 "$t/page-watch.log" 2>/dev/null;grep -aE 'darwin console: (YD_MET |YUDI_COMBO_PLAYBACK .*YUDI_PLAYBACK_DONE)' "$t/host-during.log"|tail -3|cut -c1-200; tail -2 "$o/guest-events.log"|cut -c1-148;tail -2 "$b.frames.csv";

;;
archive)
test -s "$o/finished" || { echo "await collector finish before export";exit 94; }
test "$(cat "$t/pre-boot")" = "$(cat "$b.boot-id")" || exit 93
for key in frames.csv host.log bridge.log kernel.log watch.log launcher.status net.status; do
    if test -f "$b.$key"; then cp "$b.$key" "$t/$key"; else echo "missing $key" >>"$t/archive-notes"; fi
done
grep -a 'guest_event=window_sample YUDI_WINDOW_SAMPLE ' "$o/guest-events.log" >"$t/window-samples.log" || :
echo "window sample records $(wc -l <"$t/window-samples.log")"
cat /sys/module/yudi_dma16/parameters/pool_stats >"$t/pool-end"
cd /data/local/tmp
path="$t-in/$r.tgz"
test -d "$t-in" && test ! -e "$path" && test ! -L "$path"
set -C
tar czf - "yudi-$r" "xnu-native-e2e-test/first-fault/$r" >"$path"
chown shell:shell "$path"
sha256sum "$path"

;;
prepare)
( . "$q/session.sh"; preflight )
set -eu
cd "$q"
grep 'GPU_DIAGNOSTICS_READY' "$t/arm.log"
grep -iE 'fail|missing|iommu|preempt' "$o/probes.log"|head -13
test -s "$o/pixel-preflight/before.csv";test -s "$o/pixel-preflight/after.csv"
tail -1 "$o/pools.log"|cut -c1-120
test -s "$t/vcpu.log" && test ! -s "$t/vcpu.err"
sh setup.sh prepare || { cat "$t/usage.err"|head -3;exit 1; }
awk -v first="$(head -1 "$t/fd.log" | cut -d' ' -f1)" '
 /darwin console: Y10_INSTALLED pid=[0-9]+ sha=@PLUGIN@ live=yes$/ {
   raw=$0; sub(/^\[ */,""); if ($1+0 > first) last=raw
 } END { if (last!="") print last }' "$t/host-during.log" >"$t/guest-plugin.log"
test -s "$t/guest-plugin.log"
cat "$t/guest-plugin.log"
sh setup.sh finder >"$t/finder.log" 2>&1 || { tail -6 "$t/finder.log";exit 1; }
tail -7 "$t/finder.log"
test ! -e "$o/incident";test ! -e "$o/guest-fault"
tail -2 "$b.frames.csv";screencap -p "$t/before240.png"

;;
geometry|geometry-check|geometry-fix|geometry-left|geometry-right|geometry-top|geometry-bottom)
    sh "$q/geometry.sh" "$1";;
240)
( . "$q/session.sh"; preflight )
test -s "$t/finder.log";grep -q TRACE_END "$t/finder.trace-status";grep -q '^finder-idle idle' "$o/phase"; test -s "$t/before240.png"
exec 8>"$t/geometry.lock"
flock -n 0 <&8 || exit 95
sh "$q/setup.sh" 240 8>&-
echo SAFARI_STARTED;tail -1 "$t/fd.log"

;;
lock)
( . "$q/session.sh"; preflight )
test ! -e "$t/lock-times.log"
for j in $(seq 1 335); do if grep -q 'restore: page and WebGL advanced' "$t/run240.log" && grep -q '^240 observed ' "$t/page-watch.log";then break;fi
test ! -e "$o/incident" && test ! -e "$o/guest-fault" && test ! -e "$o/finished" || exit 42; sleep 1;done
tail -4 "$t/run240.log";tail -1 "$t/page-watch.log";grep 'YD_MET 240 finish completed' "$t/host-during.log"|tail -1
test ! -e "$o/finished"
grep -q 'restore: page and WebGL advanced' "$t/run240.log"
grep -q '^240 observed ' "$t/page-watch.log"
awk -v start="$(head -1 "$t/fd.log"|cut -d' ' -f1)" '/darwin console: YUDI_COMBO_PLAYBACK .*YUDI_PLAYBACK_DONE ok=1 reason=ended/{sub(/^\[ */,"");if($1+0>start)found=1}END{exit !found}' "$t/host-during.log"
test "$(grep -c " viewport " "$t/run240.log")" = 4
awk -v start="$(head -1 "$t/fd.log" |cut -d' ' -f1)" '/darwin console: YUDI_COMBO_PLAYBACK before YUDI_PLAYBACK_DONE ok=1 reason=ended.*observed_frames=[1-9].*observed_x420_iosurface=[1-9]/{sub(/^\[ */,"");if($1+0>start)v=1} END{exit !v}' "$t/host-during.log"
sh "$q/setup.sh" phase lock-animation active
stamp(){ test ! -e "$o/incident" && test ! -e "$o/guest-fault" && test ! -e "$o/finished" || exit 42;echo "$1 $(cut -d' ' -f1 /proc/uptime) $(tail -1 "$b.frames.csv")"|tee -a "$t/lock-times.log";screencap -p "$t/$1.png"; }
stamp prelock
printf '\001\000\035\000\001\000\000\000\001\000\175\000\001\000\000\000\001\000\020\000\001\000\000\000\000\000\000\000\000\000\000\000\001\000\020\000\000\000\000\000\001\000\175\000\000\000\000\000\001\000\035\000\000\000\000\000\000\000\000\000\000\000\000\000' >> "$s/input"; sleep .16

sleep 3;stamp lock3
sleep 5;stamp lock9
sh "$q/setup.sh" phase lock-idle idle
sleep 33
stamp idle
tail -3 "$o/guest-events.log"|cut -c1-205
sh "$q/setup.sh" phase lock-wake active
wake_lock
sleep 2; stamp wake
sleep 3; stamp wake2
sh "$q/setup.sh" phase lock-idle idle


;;
unlock-start)
( . "$q/session.sh"; preflight )
test -s "$t/wake2.png" && test ! -e "$t/unlock.time" || exit 95
grep -q '^lock-idle idle' "$o/phase"
sh "$q/setup.sh" phase unlock-wait idle
tail -1 "$b.frames.csv" >"$t/unlock-before.csv"
cut -d' ' -f1 /proc/uptime >"$t/unlock.time"
echo 'Run unlock-submit immediately before operator login. Wait for UNLOCK_FRAME_READY.'
;;
unlock-submit)
( . "$q/session.sh"; preflight )
test -s "$t/unlock.time" && test ! -e "$t/unlocked.png" || exit 95
grep -q '^unlock-wait idle' "$o/phase"
# The lock animation may have idled again during the operator wait. Do not
# count bridge repeats or a stale shared line as evidence of a successful wake.
presented() {
    tail -n 20 "$b.bridge.log" | awk '
        /^source=/ {
            p=0
            if ($1=="source=shared" && / host_uploads=0 /)
                for(i=1;i<=NF;i++) if($i~/^presented=[0-9]+$/) p=substr($i,11)
        }
        END {if(p+0<=0)exit 95; print p}'
}
before=$(presented)
sh "$q/setup.sh" phase unlock-wake idle
echo "wake $(cut -d' ' -f1 /proc/uptime) presented=$before" >>"$t/unlock-wake.log"
wake_lock
for n in $(seq 1 24); do
    test ! -e "$o/incident" && test ! -e "$o/guest-fault" && test ! -e "$o/finished" || exit 42
    after=$(presented)
    test "$after" -ge "$before" || exit 95
    if test "$after" -gt "$before";then break;fi
    sleep .25
done
if test "$after" -le "$before";then
    echo "No new shared frame after wake. Do not enter credentials." | tee -a "$t/unlock-wake.log"
    exit 95
fi
echo "ready $(cut -d' ' -f1 /proc/uptime) presented=$after" >>"$t/unlock-wake.log"
echo "$after" >"$t/unlock-presented"
tail -1 "$b.frames.csv" >"$t/unlock-before.csv"
cut -d' ' -f1 /proc/uptime >"$t/unlock-submit.time"
sh "$q/setup.sh" phase unlock active
nohup setsid sh "$q/unlock-watch.sh" </dev/null >"$t/unlock-watch.log" 2>&1 & echo $! >"$t/unlock-watch.pid"
echo "UNLOCK_FRAME_READY presented=$before->$after"
;;
unlock-done)
( . "$q/session.sh"; preflight )
test -s "$t/unlock.time" && test ! -e "$t/unlocked.png" || exit 95
start=$(cat "$t/unlock-submit.time")
before=$(cat "$t/unlock-presented")
serial=$(cut -d, -f2 "$t/unlock-before.csv")
test "$serial" -gt 0
set -- $(awk '$2 ~ /^WIN_combo-ring-@TAG@-restored2(-try[0-9]+)?$/ && $3==$4 && $5==1 && $6>0 {pid=$3;win=$6}END{if (pid&&win) print pid,win}' "$t/run240.log")
test "$#" = 2
pid=$1
win=$2
mark="Y10_FRONT_$(cut -d' ' -f1 /proc/uptime|tr -d .)"
export YUDI_GPU_DIAG_CONSOLE="$s/console"
printf '%s\n' "echo $mark \$(/bin/sh /private/var/tmp/$r/geometry)" | sh "$q/collect-gpu-guest-incident.sh" console-send "$r"
for n in $(seq 1 32);do
    test ! -e "$o/incident" && test ! -e "$o/guest-fault" && test ! -e "$o/finished" || exit 42
    if awk -v start="$start" -v mark="darwin console: $mark " -v pid="$pid" -v win="$win" '
       index($0,mark){sub(/^\[ */,"");if($1+0>start && $(NF-9)==pid && $(NF-8)==pid && $(NF-7)==1 && $(NF-6)==win && $(NF-3)>0 && $(NF-2)>0) ok=1}
       END{exit !ok}' "$t/host-during.log" &&
       (tail -1 "$b.frames.csv" | awk -F, -v s="$serial" -v t="$start" '{exit !($1+0>t*1000000000 && $2>s && $3=="shared" && $4==1 && $5==0)}' ||
        tail -n 20 "$b.bridge.log" | awk -v before="$before" '/^source=shared .*host_uploads=0 / {for(i=1;i<=NF;i++)if($i~/^presented=/)p=substr($i,11)}END{exit !(p+0>before+0)}');then
        sh "$q/setup.sh" phase post-unlock-static idle
        sleep 1
        screencap -p "$t/unlocked.png"
        grep -aF "darwin console: $mark " "$t/host-during.log" |tail -1 >"$t/unlocked.geometry"
        echo "Safari visible after unlock" >>"$t/lock-times.log"
        cat "$t/unlocked.geometry"
        break
    fi
    sleep .4
done
test -s "$t/unlocked.png" || { echo 'No same-window and fresh shared frame receipt. Inspect state; do not repeat login.';exit 95; }
;;

90)
( . "$q/session.sh"; preflight )
test -s "$t/unlocked.png"
sh "$q/setup.sh" 90

;;
finish)
( . "$q/session.sh"; preflight )
for n in $(seq 1 170);do test ! -e "$o/incident" && test ! -e "$o/guest-fault" && test ! -e "$o/finished" || exit 42; if grep -q '^90 observed' "$t/page-watch.log" && grep -q '^90 observed' "$t/run90.log";then break;fi;sleep 1;done
grep -a 'YD_MET 90 finish completed' "$t/host-during.log" |tail -1
grep -a 'YUDI_COMBO_PLAYBACK after YUDI_PLAYBACK_DONE' "$t/host-during.log" |tail -1
tail -3 "$t/run90.log"
awk -v s="$(head -1 "$t/fd.log"|cut -d' ' -f1)" '/YD_MET 90 finish completed/{sub(/^\[ */,"");if ($1+0>s && $(NF-6)+0>0)f=1} /YUDI_COMBO_PLAYBACK after YUDI_PLAYBACK_DONE ok=1 reason=ended.*observed_x420_iosurface=[1-9]/{sub(/^\[ */,"");if($1+0>s)v=1}END{exit !(f&&v)}' "$t/host-during.log"
test ! -e "$o/incident" && test ! -e "$o/guest-fault" || exit 42
grep -q '90 observed' "$t/page-watch.log"
grep -aq 'YD_MET 90 finish completed' "$t/host-during.log"
grep -aq 'YUDI_COMBO_PLAYBACK after YUDI_PLAYBACK_DONE ok=1 reason=ended' "$t/host-during.log"
sh "$q/capture-gpu-first-fault.sh" stop "$r"
for i in $(seq 1 45);do test -e "$o/finished" && break;sleep 1;done
cat "$o/finished"
test -s "$o/finished" || { echo "await collector finish before export";exit 94; }
test "$(cat "$t/pre-boot")" = "$(cat "$b.boot-id")" || exit 93
for key in frames.csv host.log bridge.log kernel.log watch.log launcher.status net.status; do
    if test -f "$b.$key"; then cp "$b.$key" "$t/$key"; else echo "missing $key" >>"$t/archive-notes"; fi
done
grep -a 'guest_event=window_sample YUDI_WINDOW_SAMPLE ' "$o/guest-events.log" >"$t/window-samples.log" || :
echo "window sample records $(wc -l <"$t/window-samples.log")"
cat /sys/module/yudi_dma16/parameters/pool_stats >"$t/pool-end"
cd /data/local/tmp
path="$t-in/$r.tgz"
test -d "$t-in" && test ! -e "$path" && test ! -L "$path"
set -C
tar czf - "yudi-$r" "xnu-native-e2e-test/first-fault/$r" >"$path"
chown shell:shell "$path"
sha256sum "$path"

;;
*) echo 'usage: round.sh arm | probe-check | status | archive | prepare | 240 | lock | unlock-start | unlock-submit | unlock-done | 90 | finish';exit 2;;
esac
