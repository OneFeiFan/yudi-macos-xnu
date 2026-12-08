#!/system/bin/sh
set -eu
s=/data/local/tmp/xnu-native-e2e-test
r="$s/visible-ab"
mode=$1
module=$2
label="YUDI_VISIBLE_${mode}_SYNCED"
p=$(cat "$r/$mode.insmod.pid")
if ! grep -aq "$module" "/proc/$p/cmdline"; then exit 1; fi
if test -s "$r/$mode.bridge.pid"; then
    bridge=$(cat "$r/$mode.bridge.pid")
    if grep -aq 'mac-anland-' "/proc/$bridge/cmdline"; then kill -TERM "$bridge"; fi
fi
printf 'sync; sync; echo %s\n' "$label" >> "$s/console"
start=$(cat "$r/$mode.start")
for i in 1 2 3 4 5; do
    if dmesg | awk -v t="$start" -v label="$label" '(substr($0,2)+0) >= t && $NF == label && /darwin console:/ {found=1} END {exit !found}'; then break; fi
    sleep 1
done
printf '1\n' > /sys/module/xnu/parameters/stop_run
for i in 1 2 3 4 5 6 7 8 9 10; do
    if ! kill -0 "$p" 2>/dev/null; then break; fi
    sleep 1
done
if kill -0 "$p" 2>/dev/null; then exit 2; fi
rmmod xnu
gpu=$(cat "$r/$mode.host.pid")
if grep -aq 'vgpu[-_]daemon' "/proc/$gpu/cmdline"; then kill -TERM "$gpu"; fi
printf '%s' "$(cat "$r/saved-firmware")" > /sys/module/firmware_class/parameters/path
echo YUDI_VISIBLE_STOPPED "$mode"
