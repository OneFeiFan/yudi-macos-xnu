#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Test exported source without a device, a guest image or an Apple SDK.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -f "$tmp/check-result" "$tmp/xnu-net"; rmdir "$tmp"' EXIT
gl=tools/glmark-native/freedreno
net=tools/installer/network
python3 -B tools/gpu-b13/verify-inputs.py
python3 -B tools/gpu-b13/check-route-cost.py
bash tools/gpu-b13/check-retired-schedule.sh
bash "$gl/direct/check.sh"
c++ -std=c++17 -Wall -Wextra -Werror "$gl/check-window-result.cpp" -o "$tmp/check-result"
"$tmp/check-result"
cc -O2 -Wall -Werror "$net/xnu_net.c" -lslirp -o "$tmp/xnu-net"
python3 -B "$net/check_dhcp.py" "$tmp/xnu-net"
echo 'PASS offline models, window result classification and in-memory DHCP'
