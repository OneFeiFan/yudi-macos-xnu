#!/bin/sh
# SPDX-License-Identifier: MIT
# serve_guest.sh - (re)start the guest file server inside the chroot
cd /root/p1/guest || exit 1
for p in /proc/[0-9]*; do
  c=$(tr '\0' ' ' < "$p/cmdline" 2>/dev/null)
  case "$c" in *http.server*) kill -9 "${p##*/}" 2>/dev/null;; esac
done
setsid python3 -m http.server 8080 --bind 0.0.0.0 >> /root/p1/httpd.log 2>&1 < /dev/null &
sleep 1
ls -la /root/p1/guest/render-bench /root/p1/guest/vert.spv /root/p1/guest/frag.spv 2>/dev/null
echo SERVE_STARTED
