#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Run on REC with the same RUN for both the collector and staged guest job.
# Trigger stop only inside the verified generation, even if a PID gets reused.
set -eu
test "$#" = 3 || exit 2
manual=${YUDI_GPU_DIAG_MANUAL:-0}
case "$manual" in 0|1) ;; *) exit 2 ;; esac
session=$1
sha=$2
run=$3
case "$run" in ''|*[!a-zA-Z0-9_-]*|[-_]*) exit 2;; esac
test "${#run}" -le 48
case "$sha" in ''|*[!a-f0-9]*) exit 2;; esac
test "${#sha}" = 64
boot=$(cat /proc/sys/kernel/random/boot_id)
suffix=${session#"$boot"-}
test "$session" = "$boot-$suffix"
case "$suffix" in ''|0*|*[!0-9]*) exit 2;; esac
test "$(getprop ro.product.device)" = yudi
nd=/data/adb/yudi-native
tools=/data/local/tmp/xnu-native-e2e-test
out=$tools/first-fault/$run
rev=kit-$(printf %.16s "$sha")
disk=$(cat "$nd/releases/$rev/WORK-DISK")
b=$disk.yudi/visible-ab/zero-diag-recovery-$session
entry=/private/var/tmp/yudi-accept-$run
w=$disk.yudi/console
bound() {
 grep -Fxq "status=presented" "$nd/.recovery-result" &&
 grep -Fxq "session=$session" "$nd/.recovery-result" &&
 grep -Fxq "launcher_sha256=$sha" "$nd/.recovery-result" &&
 grep -Fxq "revision=$rev" "$nd/active.conf" &&
 grep -Fxq "launcher_sha256=$sha" "$nd/active.conf" &&
 test "$(cat /sys/module/xnu/parameters/disk)" = "$disk" &&
 test "$(cat /sys/module/xnu/parameters/console_in)" = "$w" &&
 test "$(head -n 1 "$out/frame-source")" = "$b"
}
bound
case "$(getprop init.svc.recovery)" in
 running) ;;
 stopped)
  grep -Eq '^YUDI_SOLO_READY before_kb=[0-9]+ after_kb=[0-9]+$' "$b.solo.log"
  grep -Fxq YUDI_SOLO_ADB_BOUND "$b.solo.log"
  display=$(cat /tmp/yudi-recovery-live/native.pid)
  case "$display" in ''|0*|*[!0-9]*) exit 2 ;; esac
  test "$(readlink -f "/proc/$display/exe")" = "$nd/releases/$rev/rec/yudi-native-display"
  test "$(readlink "/proc/$display/fd/1")" = "$b.native.log"
  ;;
 *) exit 1 ;;
esac
test -f "$out/ready"
grep -q ' stream_ready source=' "$out/guest-events.log"
for f in finished incident guest-fault; do test ! -e "$out/$f"; done
H=$(cat "$b.host.pid"); I=$(cat "$b.insmod.pid")
if test -s "$b.native.pid" && test ! -e "$b.bridge.pid" && grep -q '^YUDI_PANEL_STARTED$' "$b.native.log"; then
 B=$(cat "$b.native.pid")
 test "$B" = "$(cat /tmp/yudi-recovery-live/native.pid)"
 test "$(readlink -f "/proc/$B/exe")" = "$nd/releases/$rev/rec/yudi-native-display"
else
 B=$(cat "$b.bridge.pid")
fi
for p in "$H" "$B" "$I"; do
 case "$p" in ''|0*|*[!0-9]*) exit 2;; esac
 test -r "/proc/$p/stat"
done
test "$B" = "$(sed -n '2p' "$out/frame-source")"
test "$(sed 's/^.*) //' "/proc/$B/stat" | cut -d' ' -f20)" = "$(sed -n '3p' "$out/frame-source")"
echo "STARTED $session $run"
while bound; do
 if test -e "$out/incident" || test -e "$out/guest-fault" || test -f "$out/finished"; then
  echo "collector finished or incident"
  cat "$out/incident" 2>/dev/null || :
  if test "$manual" = 1; then
   # The logged-in runner must stop its own workload and confirm it.
   echo GUEST_STOP_REQUIRED
   exit 0
  fi
  exec 9>"$tools/.guest-console.lock"
  flock -x 0 <&9
  bound || exit 3
  test ! -f "$tools/.guest-console-incomplete" || exit 4
  printf '(cd %s && sh session.sh stop) > /dev/console 2>&1\n' "$entry" >> "$w"
  echo STOP_REQUESTED
  exit 0
 fi
 read -r stamp j </proc/uptime; printf '%s ' "$stamp";tr '\n' ' ' <"$out/phase"
 awk '{sub(/^[0-9]+ [(].*[)] /,"");printf "%s %s ",$12+$13,$22}' /proc/$H/stat /proc/$B/stat /proc/$I/stat
 awk '/^MemAvailable:/{printf "%s ",$2}' /proc/meminfo
 awk 'FNR==1{a=b=0} $1=="ino:"{a=$2} $1=="size:"{b=$2} $1=="exp_name:" && a && b && !seen[a]++{bytes+=b;n++} END{print bytes+0,n+0}' /proc/$H/fdinfo/[0-9]* /proc/$B/fdinfo/[0-9]* 2>/dev/null || echo "missing"
 sleep 1
done
exit 3
