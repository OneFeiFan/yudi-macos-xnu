# SPDX-License-Identifier: MIT
blank 16777216; : > /input
load_macos input_in=/input
until_seen 200 "BENCH: ready"; sleep 2
while read -r f n; do echo "BENCH send $n" > /dev/kmsg; cat "/mnt/input/$f" >> /input; /bin/busybox usleep 300000; done < /mnt/input/list
sleep 3; echo "BENCH: DONE" > /dev/kmsg
