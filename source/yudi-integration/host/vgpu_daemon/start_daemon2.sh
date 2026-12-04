#!/bin/sh
# SPDX-License-Identifier: MIT
# start_daemon2.sh - chroot-side: device nodes (incl. contiguous dma-heap) + vgpu_daemon
set -u
MAJ=${1:-10}
MIN=${2:-125}
LOG=/root/p1/vgpu_daemon.log
kill_daemon() {
  for pid in $(pgrep -f vgpu_daemon); do kill -9 "$pid" 2>/dev/null; done
  for pid in $(pgrep -f daemon_supervisor.sh); do kill -9 "$pid" 2>/dev/null; done
}
kill_daemon
sleep 1
rm -f /dev/xnu-hostcall
mknod /dev/xnu-hostcall c "$MAJ" "$MIN" || { echo MKNOD_FAIL; exit 1; }
chmod 666 /dev/xnu-hostcall
mkdir -p /dev/dma_heap
for n in "qcom,display 12" "qcom,demura 13" "qcom,qseecom 10" "qcom,adsp 5" "qcom,audio-ml 14" "qcom,user-contig 6" "qcom,system 0" "system 1"; do
  set -- $n
  rm -f "/dev/dma_heap/$1"
  mknod "/dev/dma_heap/$1" c 248 "$2" || { echo HEAP_MKNOD_FAIL; exit 1; }
  chmod 666 "/dev/dma_heap/$1"
done
ls -la /dev/xnu-hostcall /dev/dma_heap/qcom,display
: > "$LOG"
setsid sh /root/p1/daemon_supervisor.sh >> "$LOG" 2>&1 < /dev/null &
sleep 2
echo "daemon pid: $(pidof vgpu_daemon)"
tail -5 "$LOG"
echo START_DAEMON_DONE
