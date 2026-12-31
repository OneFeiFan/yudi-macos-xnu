#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Keep a second, read-only REC timeline on the computer, independent of tablet writeback."""
import argparse
import os
import re
import shlex
import subprocess
import time

# Require the exact boot and session in both the controller and the collector.
# Never save a raw kernel log, general guest console output, process list or URLs.
REMOTE = r"""
set -eu
root=/data/adb/yudi-native
out=/data/local/tmp/xnu-native-e2e-test/first-fault/$run
test "$(getprop ro.product.device)" = yudi
test "$(cat /proc/sys/kernel/random/boot_id)" = "${session%-*}"
grep -Fxq "session=$session" "$root/.recovery-result"
grep -Fxq 'status=presented' "$root/.recovery-result"
grep -Fxq "launcher_sha256=$sha" "$root/.recovery-result"
grep -Fxq "launcher_sha256=$sha" "$root/active.conf"
name=$(sed -n 's/^revision=//p' "$root/active.conf")
test "$name" = "kit-$(printf %.16s "$sha")"
slot=$root/releases/$name
disk=$(cat "$slot/WORK-DISK")
test "$(cat /sys/module/xnu/parameters/disk)" = "$disk"
test "$(cat /sys/module/firmware_class/parameters/path)" = "$slot/firmware"
base="$disk.yudi/visible-ab/zero-diag-recovery-$session"
case "$(getprop init.svc.recovery)" in
 running) ;;
 stopped)
  grep -Eq '^YUDI_SOLO_READY before_kb=[0-9]+ after_kb=[0-9]+$' "$base.solo.log"
  grep -Fxq YUDI_SOLO_ADB_BOUND "$base.solo.log"
  display=$(cat /tmp/yudi-recovery-live/native.pid)
  case "$display" in ''|0*|*[!0-9]*) exit 2 ;; esac
  test "$(readlink -f "/proc/$display/exe")" = "$slot/rec/yudi-native-display"
  test "$(readlink "/proc/$display/fd/1")" = "$base.native.log"
  ;;
 *) exit 1 ;;
esac
test "$(head -n 1 "$out/frame-source")" = "$base"
test -f "$out/ready"
for f in finished incident guest-fault; do test ! -e "$out/$f"; done
test -r "$base.frames.csv"
test -r /sys/class/kgsl/kgsl-3d0/snapshot/faultcount
grep -q ' stream_ready source=' "$out/guest-events.log"
read -r since _ < /proc/uptime
echo "BOUND $session $run $sha $since"
(
 while test ! -e "$out/finished"; do
  read -r t _ < /proc/uptime
  test "$(cat /sys/module/xnu/parameters/disk 2>/dev/null)" = "$disk" || break
  printf 'T %s %s %s %s\n' "$t" "$(cat "$out/phase")" "$(tail -1 "$base.frames.csv")" "$(cat /sys/class/kgsl/kgsl-3d0/snapshot/faultcount)"
  if test -s "$out/samples.log"; then
   printf 'S %s\n' "$(tail -1 "$out/samples.log")"
  fi
  if test -r "$out/incident"; then echo "INCIDENT $(cat "$out/incident")";fi
  sleep .5
 done
 if test -e "$out/finished"; then
  if test -e "$out/incident"; then echo "INCIDENT $(cat "$out/incident")"; fi
  echo "FINISHED $(cat "$out/finished")"
 fi
) &
sampler=$!
timeout 3540 dmesg -w | awk -v min="$since" '
 /^\[ *[0-9]+\.[0-9]+\]/ {
    line=$0
    sub(/^\[ */, "")
    if ($0+0 < min-1) next
    if (line ~ /fki: darwin console: (YUDI_(SCANOUT_|BOMAP|RENDER_|DARWIN_|PRESSURE_|PLAYBACK_|COMBO_|STOP_ARMED)|YD_(MET |CPU_)|YudiGpu: |XnuDisplay: )/ ||
        line ~ /KGSL fault|GPU hang detected|CP opcode error|adreno_gpu_fault|kgsl_mmu_pagefault|IOMMU fault|Kernel panic|soft lockup|hard LOCKUP|watchdog bite|Out of memory: Killed process/) {
        print substr(line,1,768);fflush()
    }
 }'
wait "$sampler"
"""


def command(serial, session, sha, run):
    for value, pattern in [(serial,r'[A-Za-z0-9_.-]{1,64}'),
                           (session,r'[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}-[1-9][0-9]{0,8}'),
                           (sha,r'[0-9a-f]{64}'),(run,r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}')]:
        if not re.fullmatch(pattern, value):
            raise ValueError('bad REC identity')
    remote = f'session={session}\nsha={sha}\nrun={run}\n'+REMOTE
    return ['adb','-s',serial,'shell','-T','sh -c '+shlex.quote(remote)]


def record(stream, out, identity):
    started = time.monotonic_ns()
    bound = finished = incident = False
    try:
        for raw in stream:
            line = raw.rstrip(b'\r\n')
            if not bound and not re.fullmatch(rb'BOUND ' + re.escape(identity) + rb' [0-9]+(?:[.][0-9]+)?', line):
                raise RuntimeError('missing REC identity receipt')
            if not bound:
                print(line.decode('ascii'),flush=True)
            bound = True
            incident |= line.startswith(b'INCIDENT ')
            finished |= bool(re.fullmatch(rb'FINISHED [0-9]+(?:[.][0-9]+)?', line))
            out.write(str(time.monotonic_ns()-started).encode()+b' '+line+b'\n')
            out.flush()
            if finished:
                break
    finally:
        state = b'complete' if finished else b'interrupted'
        out.write(b'END '+state+b' incident_seen='+str(int(incident)).encode()+b'\n')
        out.flush()
        os.fsync(out.fileno())
    return 0 if finished and not incident else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ['serial','session','sha','run','output']:
        parser.add_argument(field)
    args = parser.parse_args()
    cmd = command(args.serial,args.session,args.sha,args.run)
    with open(args.output,'xb',opener=lambda path,flags:os.open(path, flags, 0o600)) as out:
        with subprocess.Popen(cmd,stdout=subprocess.PIPE,stdin=subprocess.DEVNULL) as adb:
            try:
                identity = f'{args.session} {args.run} {args.sha}'.encode('ascii')
                return record(adb.stdout,out,identity)
            finally:
                if adb.poll() is None:
                    adb.terminate()


if __name__ == '__main__':
    raise SystemExit(main())
