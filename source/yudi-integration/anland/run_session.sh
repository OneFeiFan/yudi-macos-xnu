#!/bin/bash
# SPDX-License-Identifier: GPL-3.0
# run_session.sh - start the Anland-patched Plasma Wayland session inside the chroot
# Usage: run_session.sh [/run/display.sock]
# Env: RUN_VKMARK=1 also runs vkmark once the session socket appears.
set -u
SOCK="${1:-/run/display.sock}"
export XDG_RUNTIME_DIR=/run/user/0
mkdir -p "$XDG_RUNTIME_DIR"; chmod 0700 "$XDG_RUNTIME_DIR"
export ANLAND_SOCKET="$SOCK" ANLAND=1 ANLAND_DRM_DEVICE=/dev/dri/renderD128
export ANLAND_SKIP_IMPLICIT_SYNC_WAIT=1
export MESA_LOADER_DRIVER_OVERRIDE=kgsl GALLIUM_DRIVER=kgsl FD_FORCE_KGSL=1
export QT_QPA_PLATFORM=wayland
export XDG_CURRENT_DESKTOP=KDE XDG_SESSION_DESKTOP=KDE XDG_SESSION_TYPE=wayland

if [ "${RUN_VKMARK:-0}" = 1 ]; then
  (
    for i in $(seq 1 120); do
      [ -S "$XDG_RUNTIME_DIR/wayland-0" ] && break
      sleep 1
    done
    sleep 15
    export WAYLAND_DISPLAY=wayland-0
    echo "VKMARK_START $(date)" > /root/vkmark.log
    vkmark --size 1280x800 >> /root/vkmark.log 2>&1
    echo "VKMARK_RC=$?" >> /root/vkmark.log
  ) &
fi

exec /root/anland/producers/kde/Debian13_v5/startup.sh "$SOCK"
