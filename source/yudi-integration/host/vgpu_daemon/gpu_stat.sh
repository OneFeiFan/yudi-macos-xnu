#!/bin/sh
# SPDX-License-Identifier: MIT
# gpu_stat.sh - daemon + virgl worker state (run inside the GPU namespace)
echo ===DAEMON===
ps -ef | grep -E 'vgpu_daemon|virgl' | grep -v grep | head -8
echo ===VIRGLCHILDREN===
n=0
for p in /proc/[0-9]*; do
  c=$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null)
  case "$c" in *virgl_render_server*) n=$((n+1));; esac
done
echo "virgl_render_server processes: $n"
echo ===LOG===
tail -10 /root/p1/vgpu_daemon.log 2>/dev/null || echo no_log
echo GPU_STAT_DONE
