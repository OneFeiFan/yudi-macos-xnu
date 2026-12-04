#!/system/bin/sh
# SPDX-License-Identifier: GPL-3.0
# launch_bridge.sh - start the mac->Anland bridge detached in its own mount ns
pkill -9 -f mac-anland-bridge 2>/dev/null
sleep 1
setsid /data/local/chroots/debian-arm64/enter-anland-ns bash -lc \
  'export SWAP_RB=1; exec /root/macbridge/build/mac-anland-bridge /run/display.sock /mac/fb.raw 1280 800 /mac/input-in > /root/macbridge/bridge.log 2>&1' \
  </dev/null >/dev/null 2>&1 &
echo BRIDGE_STARTED
