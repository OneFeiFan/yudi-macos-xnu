#!/system/bin/sh
# Explicit first-install action on an offline work disk. Never selects a default release.
set -eu
umask 077
fail() { echo "YUDI_SETUP_FAILED $*" >&2; exit 1; }
test "$(id -u)" = 0 || fail 'root required'
test "$#" = 1 || fail 'usage: install-kit-guest.sh LAUNCHER_SHA256'
sha=$1
case "$sha" in *[!a-f0-9]*) fail 'invalid launcher digest';; esac
test "${#sha}" = 64 || fail 'invalid launcher digest'
root=/data/adb/yudi-macos/releases/kit-$(printf '%.16s' "$sha")
test "$(readlink -f "$root")" = "$root" || fail 'unexpected release path'
test "$(stat -c '%u:%g:%a' "$root")" = 0:0:700 || fail 'release ownership'
test "$(sha256sum "$root/start.sh" | cut -d ' ' -f1)" = "$sha" || fail 'launcher checksum'
sh "$root/start.sh" --check
state=$root/run/state
mkdir -p "$state"
exec 9>"$state/.install.lock"
flock -n 0 <&9 || fail 'installation already in progress'
for module in xnu yudi_scanout yudi_dma16; do
    test ! -d "/sys/module/$module" || fail "stop the previous session and release $module first"
done
nonce=$(tr -d '-' </proc/sys/kernel/random/uuid)
log=$state/setup-$nonce.log
console=$state/console
transaction=$root/guest/guest-install.sh
matches() { dmesg | grep -aF "darwin console: $1" | tail -1; }
owned() {
    test -r /sys/module/xnu/parameters/console_in &&
        test "$(cat /sys/module/xnu/parameters/console_in)" = "$console"
}
feed() {
    owned || fail 'guest console changed'
    printf '%s\n' "$1" >> "$console"
}
receipt() {
    for step in $(seq 1 "$2"); do
        line=$(matches "$1")
        if [ -n "$line" ]; then printf '%s\n' "$line"; return 0; fi
        owned || fail 'guest exited during setup'
        sleep 1
    done
    fail "missing receipt $1; see $log and current guest console"
}
echo "YUDI_SETUP_BEGIN $nonce"
insmod "$root/modules/yudi_dma16.ko"
insmod "$root/modules/yudi_scanout.ko"
old_path=$(cat /sys/module/firmware_class/parameters/path)
sh "$root/boot-probe.sh" install >"$log" 2>&1 9>&- &
loader=$!
for step in $(seq 1 90); do
    if owned; then break; fi
    kill -0 "$loader" 2>/dev/null || { cat "$log"; fail 'boot probe exited'; }
    sleep 1
done
owned || fail 'installer guest did not load'
# The console queue is file backed. The guest consumes the line once its shell is ready.
feed "/bin/echo KIT_READY_$nonce"
receipt "KIT_READY_$nonce" 150
for line in '/sbin/mount -P 1' '/usr/libexec/init_data_protection' '/sbin/mount -P 2'; do
    feed "$line"
    sleep 1
done
feed "/sbin/mount -uw /System/Volumes/Data && /bin/echo DATA_READY_$nonce"
receipt "DATA_READY_$nonce" 45
file=/private/var/tmp/kit-$nonce.sh
feed "umask 077; /bin/cat > $file <<'EOF_$nonce'"
while IFS= read -r line || [ -n "$line" ]; do
    feed "$line"
    sleep .1
done < "$transaction"
feed "EOF_$nonce"
expected=$(sha256sum "$transaction" | cut -d ' ' -f1)
feed "if [ \"\$(/usr/bin/shasum -a 256 $file | /usr/bin/awk '{print \$1}')\" = $expected ]; then /bin/sh -eu $file; rc=\$?; else rc=90; fi"
feed "/bin/sync && /bin/echo KIT_RESULT_${nonce}=\$rc"
result=$(receipt "KIT_RESULT_${nonce}=" 240)
echo "$result"
case "$result" in *"KIT_RESULT_${nonce}=0") ;; *) fail 'installer failed, guest retained for inspection';; esac
owned || fail 'unexpected console owner'
echo 1 > /sys/module/xnu/parameters/stop_run
for step in $(seq 1 60); do
    kill -0 "$loader" 2>/dev/null || break
    sleep 1
done
kill -0 "$loader" 2>/dev/null && fail 'guest stop still pending'
wait "$loader" || true
if [ -d /sys/module/xnu ]; then
    owned || fail 'module changed during stop'
    test "$(cat /sys/module/xnu/refcnt)" = 0 || fail 'installer still in use'
    rmmod xnu
fi
if [ "$(cat /sys/module/firmware_class/parameters/path)" = "$root/firmware" ]; then
    printf '%s\n' "$old_path" > /sys/module/firmware_class/parameters/path
fi
sync
echo "YUDI_GUEST_INSTALLED $nonce"
