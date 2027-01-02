# SPDX-License-Identifier: MIT
blank 16777216
load_macos rec_bt=1
i=0; while [ ! -e /dev/xnu-bt ] && [ $i -lt 600 ]; do usleep 100000; i=$((i+1)); done
ls -l /dev/xnu-bt | sed 's/^/BENCH-HOST /'
sleep 5      # the chip needs its time on the tablet too
/mnt/bt-chip &
chip=$!
until_ended 1200
wait $chip; echo "BENCH-HOST chip rc $?"
rmmod xnu && echo "BENCH: ok   the module unloads" || echo "BENCH: FAIL the module stays"
