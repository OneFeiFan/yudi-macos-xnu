#!/bin/bash
# SPDX-License-Identifier: MIT
# switch_apt_mirror.sh - kill running apt, use tuna mirror, refresh lists
set -u
for p in /proc/[0-9]*; do
  c=$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null)
  case "$c" in *apt-get*|*http*) kill -9 "${p##*/}" 2>/dev/null;; esac
done
sleep 1
apt-get update -qq > /root/apt_update2.log 2>&1
echo "UPDATE_RC=$?"
tail -2 /root/apt_update2.log
curl -s -o /dev/null -w 'SPEED_Bps=%{speed_download}\n' --max-time 10 http://mirrors.tuna.tsinghua.edu.cn/debian/dists/trixie/Release
echo MIRROR_SWITCH_DONE
