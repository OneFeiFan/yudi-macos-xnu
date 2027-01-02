# SPDX-License-Identifier: MIT
blank 16777216; : > /input
load_macos input_in=/input
until_seen 200 "BENCH: ready"; sleep 1
cat /mnt/pad/hello >> /input; until_seen 30 "XnuInput: trackpad"; sleep 3
for f in /mnt/pad/frame-*; do cat "$f" >> /input; /bin/busybox usleep 9000; done
echo "BENCH frames sent" > /dev/kmsg; until_seen 60 "BENCH: DONE"; until_ended 40
