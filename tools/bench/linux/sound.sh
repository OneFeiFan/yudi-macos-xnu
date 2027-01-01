# SPDX-License-Identifier: MIT
blank 16777216
load_macos rec_audio=1
i=0; while [ ! -e /dev/xnu-shm ] && [ $i -lt 600 ]; do usleep 100000; i=$((i+1)); done
ls -l /dev/xnu-shm | sed 's/^/BENCH-HOST /'
/mnt/yudi-sound --gain 0 > /ram/sound.pcm 2> /ram/sound.log &
player=$!
sleep 1
/mnt/yudi-sound > /dev/null 2>&1 && echo "BENCH: FAIL two readers" || echo "BENCH: ok   one reader only"
until_ended 1200
wait $player; echo "BENCH-HOST player rc $?"; cat /ram/sound.log
cp /ram/sound.pcm /mnt/sound.pcm
rmmod xnu && echo "BENCH: ok   the module unloads" || echo "BENCH: FAIL the module stays"
[ -e /dev/xnu-shm ] && echo "BENCH: FAIL the device stays"
