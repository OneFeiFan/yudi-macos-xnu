#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Test exported source without a device, a guest image or an Apple SDK.
set -euo pipefail
cd "$(dirname "$0")/.."
tmp=$(mktemp -d)
trap 'rm -f "$tmp/check-result" "$tmp/xnu-net" "$tmp/audio" "$tmp/audio-output" "$tmp/client.o" "$tmp/lifecycle"; rmdir "$tmp"' EXIT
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
# Exercise the REC process hand-offs without hardware, a network or media.
wifi=tools/boot-menu/wifi
opts=(-Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined
      -fno-sanitize-recover=all -fno-omit-frame-pointer)
cc -std=gnu11 "${opts[@]}" -no-pie -I/usr/include/libdrm -Ivendor/anland/common \
  tests/test_fox_audio.c vendor/anland/common/socket_utils.c -o "$tmp/audio"
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 "$tmp/audio"
cc -std=gnu11 "${opts[@]}" -no-pie -pthread -I/usr/include/libdrm -Ivendor/anland/common \
  tests/test_fox_audio_output.c vendor/anland/common/socket_utils.c -o "$tmp/audio-output"
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 "$tmp/audio-output"
gcc -std=gnu11 "${opts[@]}" -I"$wifi" -c "$wifi/scan-client.c" -o "$tmp/client.o"
g++ -std=c++17 "${opts[@]}" -I"$wifi" -no-pie tests/fox_wifi_lifecycle.cpp "$tmp/client.o" -o "$tmp/lifecycle"
"$tmp/lifecycle"
echo 'PASS offline models, window result classification, DHCP, REC PCM and station lifecycle'
