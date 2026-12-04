#!/bin/sh
# SPDX-License-Identifier: MIT
set -e
cd /root/p1
cc -O2 -Wall -Wextra -I/opt/virgl/include -I/root/p1/vgpu \
   /root/p1/vgpu/vgpu_daemon.c -o /root/p1/vgpu/vgpu_daemon \
   -L/opt/virgl/lib/aarch64-linux-gnu -lvirglrenderer \
   -Wl,-rpath,/opt/virgl/lib/aarch64-linux-gnu
echo DAEMON_REBUILT
