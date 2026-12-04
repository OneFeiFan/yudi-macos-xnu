#!/bin/sh
# SPDX-License-Identifier: MIT
set -u
if pidof dnsmasq >/dev/null 2>&1; then echo DNSMASQ_RUNNING; else
  setsid dnsmasq --interface=xnu0 --bind-interfaces --except-interface=lo \
    --dhcp-range=192.168.77.2,192.168.77.50,12h \
    --dhcp-option=3,192.168.77.1 --dhcp-option=6,192.168.77.1 \
    --pid-file=/run/dnsmasq-xnu0.pid > /root/p1/dnsmasq.log 2>&1 < /dev/null &
  sleep 1
fi
pidof dnsmasq || echo DNSMASQ_NOT_RUNNING
tail -5 /root/p1/dnsmasq.log 2>/dev/null
echo DNS_START_DONE
