#!/bin/sh
# SPDX-License-Identifier: MIT
# start_daemon.sh - chroot-side: create /dev/xnu-hostcall (argv: major minor) and start vgpu_daemon
set -u
MAJ=${1:-10}
MIN=${2:-125}
LOG=/root/p1/vgpu_daemon.log
kill_daemon() {
  for p in /proc/[0-9]*; do
    if tr '\0' ' ' < "$p/cmdline" 2>/dev/null | grep -q vgpu_daemon; then
      kill -9 "${p##*/}" 2>/dev/null
    fi
  done
}
kill_daemon
sleep 1
rm -f /dev/xnu-hostcall
mknod /dev/xnu-hostcall c "$MAJ" "$MIN" || { echo MKNOD_FAIL; exit 1; }
chmod 666 /dev/xnu-hostcall
ls -la /dev/xnu-hostcall /dev/dma_heap/system
: > "$LOG"
LD_LIBRARY_PATH=/opt/virgl/lib/aarch64-linux-gnu \
VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/freedreno_icd.aarch64.json \
  setsid /root/p1/vgpu/vgpu_daemon -vv >> "$LOG" 2>&1 < /dev/null &
sleep 2
echo "daemon pid: $(pidof vgpu_daemon)"
tail -5 "$LOG"
echo START_DAEMON_DONE
