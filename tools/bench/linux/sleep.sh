# SPDX-License-Identifier: MIT
# Puts macOS to sleep, looks whether it is, and wakes it with a key. Twice, and
# once more by the power key of power.go.
blank 16777216; : > /input

if [ -n "${BENCH_AMP:-}" ]; then   # all eight as on the tablet, four small ones first
    load_macos input_in=/input cpus=8 cpu_first=0 yudi_amp=1
else
    load_macos input_in=/input cpus="${BENCH_CPUS:-1}"
fi
for n in 1 2 3; do
    until_seen 300 "BENCH: awake $n"
    if [ $n = 3 ]; then sleep 6; printf '\121\131\040\000\001\000\000\000' >> /input; fi
    i=0; while [ $i -lt 120 ] && [ "$(dmesg | grep -c 'linux64: system sleep')" -lt $n ]; do /bin/busybox usleep 500000; i=$((i+1)); done
    [ -z "${BENCH_DUMP:-}" ] || { echo 1 > /sys/module/xnu/parameters/dump_threads; sleep 3; }
    a=$(dmesg | grep -c 'BENCH: beat'); sleep 20; b=$(dmesg | grep -c 'BENCH: beat')
    echo "BENCH-HOST asleep $n: $((b-a)) beats in 20 s"
    # A battery report and the pen in the air do not wake it, a key does.
    printf '\121\131\001\000\062\000\000\000' >> /input; sleep 2
    [ "$(dmesg | grep -c 'linux64: system wake')" = $((n-1)) ] && echo "BENCH: ok   sleeps through a battery report" || echo "BENCH: FAIL woke by itself"
    printf '\001\000\071\000\001\000\000\000\000\000\000\000\000\000\000\000' >> /input
done
until_ended 120
