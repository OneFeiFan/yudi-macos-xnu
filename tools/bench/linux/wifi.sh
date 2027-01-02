# SPDX-License-Identifier: MIT
blank 16777216
chroot /r /bin/sh /bench/linux/rec-world.sh
: > /input
load_macos rec_wifi=1 rec_wifi_native=1 input_in=/input
(until_seen 1200 "linux64: system sleep"; sleep 20; printf '\001\000\071\000\001\000\000\000\001\000\071\000\000\000\000\000\000\000\000\000\000\000\000\000' >> /input) &
while [ ! -d /sys/module/xnu ] || [ ! -e /sys/class/net/xnu0 ]; do sleep 0.2; done
chroot /r /bin/sh /bench/linux/rec-up.sh
until_seen 60 "BENCH: hello"
(until_seen 1200 "BENCH: KICK"; chroot /r nsenter -n -t "$(cat /r/tmp/ap/ns)" /usr/sbin/hostapd_cli -p /tmp/ap/ctl -i wlan1 deauthenticate ff:ff:ff:ff:ff:ff > /dev/null) &
if [ -e /sys/module/xnu/parameters/bench_lose ]; then
    (until_seen 1200 "BENCH: OUTAGE"; echo 2 > /sys/module/xnu/parameters/bench_lose; sleep 5; echo 1 > /sys/module/xnu/parameters/bench_lose) &
fi
until_seen 1200 "BENCH: DONE"
grep -aE "yudi: |CONNECTED" /r/tmp/wpa.debug | tail -12 | sed "s/^/BENCH-HOST wpa /"
grep -v IP6 /r/tmp/dump.log | tail -12 | sed "s/^/BENCH-HOST /"
