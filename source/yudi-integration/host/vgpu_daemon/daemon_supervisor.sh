#!/bin/sh
# SPDX-License-Identifier: MIT
# daemon_supervisor.sh - keep vgpu_daemon alive; restart if it exits
LOG=/root/p1/vgpu_daemon.log
export LD_LIBRARY_PATH=/opt/virgl/lib/aarch64-linux-gnu
export VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/freedreno_icd.aarch64.json
echo "supervisor: starting" >> "$LOG"
while true; do
  /root/p1/vgpu/vgpu_daemon -vv >> "$LOG" 2>&1
  rc=$?
  echo "supervisor: daemon exited rc=$rc, restart in 1s" >> "$LOG"
  sleep 1
done
