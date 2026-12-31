#!/bin/sh
# After xnu.ko loaded: the station, then the guest's network.
export PATH=/system/bin:/usr/sbin:/usr/bin:/sbin:/bin YUDI_REC_SCAN=1
W=/tmp/yudi-wifi
ip link set wlan0 up
(while [ $(( $(cat /sys/class/net/xnu0/flags) & 1 )) = 0 ]; do sleep 0.1; done; tcpdump -Z root -i xnu0 -n -e -l -tt 2>&1 | sed -u "s/^/xnu0 /" > /tmp/dump.log) &
(tcpdump -Z root -i wlan0 -n -e -l -tt 2>&1 | sed -u "s/^/wlan0 /" > /tmp/dump2.log) &
/system/bin/sh $W/run/link.sh ready 2>&1 | sed 's/^/BENCH-REC link: /'
/system/bin/sh $W/run/guest.sh standby > /tmp/net.log 2>&1 &
sleep 4; sed 's/^/BENCH-REC net: /' /tmp/net.log
