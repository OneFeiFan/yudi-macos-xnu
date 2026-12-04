#!/bin/bash
# SPDX-License-Identifier: MIT
# inject.sh - type into the hosted macOS via XnuInput (evdev records appended to input_in)
# usage: inject.sh type "text" key return sleep 1 ...
set -u
export ADB_SERVER_SOCKET=tcp:127.0.0.1:5037
CH=/data/local/chroots/debian-arm64
adb shell "rm -f $CH/rootfs/root/p1/inject.bin"
adb shell "$CH/enter-gpu-ns python3 /root/p1/xnu-input.py --file /root/p1/inject.bin $*" >/dev/null 2>&1
adb shell "cat $CH/rootfs/root/p1/inject.bin >> /data/local/tmp/xnu/input-in; wc -c < /data/local/tmp/xnu/input-in"
echo INJECT_DONE
