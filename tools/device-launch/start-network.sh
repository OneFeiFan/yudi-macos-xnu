#!/system/bin/sh
set -eu
s=/data/local/tmp/xnu-native-e2e-test
if test "$(cat /sys/module/xnu/parameters/disk)" != "$s/desktop-test-disk.restored-20261203.img"; then
    exec sh "$s/desktop-handoff/ordered-submit-20261202/android-ordered-browser-net-up.sh"
fi
for attempt in $(seq 1 80); do
    if test -r /sys/class/net/xnu0/ifindex; then
        exec sh "$s/restored-browser-net.sh" start
    fi
    sleep .25
done
printf '%s\n' 'Restored guest did not register xnu0' >&2
exit 1
