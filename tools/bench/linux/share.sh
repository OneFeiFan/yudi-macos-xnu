# SPDX-License-Identifier: MIT
blank 16777216
mkdir -p /share /tmp; printf "hello android" > /share/from-android.txt; echo x > "/share/照片 1.txt"; echo x > "/share/é.txt"
chown -R 1023:1023 /share; chmod 777 /share; chmod 666 /share/*
load_macos
while [ ! -e /sys/class/net/xnu0 ]; do sleep 0.2; done; ip link set lo up; ip addr add 192.168.77.1/24 dev xnu0; ip link set xnu0 up
/mnt/share-bench bench-share /share 501 &
until_seen 200 "BENCH: DONE"; until_ended 40
rmmod xnu && echo "BENCH: ok   the module unloads" || echo "BENCH: FAIL the module unloads"
grep -q "hello mac" /share/renamed.txt && echo "BENCH: ok   the file is there for Android" || echo "BENCH: FAIL the file is there for Android"
