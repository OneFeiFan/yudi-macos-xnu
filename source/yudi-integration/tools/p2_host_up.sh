#!/bin/bash
# SPDX-License-Identifier: MIT
# p2_host_up.sh - after the tablet boots: xnu0 network, dnsmasq, HTTP server, vgpu_daemon (device mode)
set -u
export ADB_SERVER_SOCKET=tcp:127.0.0.1:5037
CH=/data/local/chroots/debian-arm64
echo "=== XNU0 ==="
adb shell 'ip addr replace 192.168.77.1/24 dev xnu0; ip link set xnu0 up; ip -o addr show xnu0 | head -1'
echo "=== HTTPD + DNSMASQ (chroot) ==="
adb shell "$CH/enter-gpu-ns sh -c '
  cd /root/p1/guest && (netstat -tln 2>/dev/null | grep -q \":8080 \" || setsid python3 -m http.server 8080 --bind 0.0.0.0 > /root/p1/httpd.log 2>&1 < /dev/null &)
  command -v dnsmasq >/dev/null || apt-get install -y -qq dnsmasq-base >/tmp/dnsmasq_install.log 2>&1
  for p in /proc/[0-9]*; do tr \"\\0\" \" \" < \"\$p/cmdline\" 2>/dev/null | grep -q \"dnsmasq.*xnu0\" && kill -9 \${p##*/} 2>/dev/null; done
  setsid dnsmasq --interface=xnu0 --bind-interfaces --except-interface=lo --dhcp-range=192.168.77.2,192.168.77.50,12h --dhcp-option=3,192.168.77.1 --dhcp-option=6,192.168.77.1 --pid-file=/run/dnsmasq-xnu0.pid > /root/p1/dnsmasq.log 2>&1 < /dev/null &
  sleep 1
  netstat -tln 2>/dev/null | grep -E \":8080 |:67 \" || echo NO_LISTENERS
  echo HOST_SERVICES_OK
'" 2>&1
echo "=== HOSTCALL DEV ==="
adb shell 'stat -c "%t %T" /dev/xnu-hostcall 2>/dev/null || echo no_hostcall'
echo P2_HOST_UP_DONE
