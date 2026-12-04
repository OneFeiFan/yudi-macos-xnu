#!/system/bin/sh
# SPDX-License-Identifier: MIT
echo BEFORE
ip -s link show xnu0 | tail -4
grep '^Icmp:' /proc/net/snmp | tail -1 | awk '{print "InEchos="$10" OutEchoReps="$22}'
printf 'ping -c 1 192.168.77.1\n' >> /data/local/tmp/xnu/console-in
sleep 5
echo AFTER
ip -s link show xnu0 | tail -4
grep '^Icmp:' /proc/net/snmp | tail -1 | awk '{print "InEchos="$10" OutEchoReps="$22}'
