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
sh "$root/start.sh" --check install
disk=$(cat "$root/WORK-DISK")
state=$disk.yudi
if [ ! -e "$state" ]; then mkdir -m 700 "$state"; fi
test "$(readlink -f "$state")" = "$state" && test "$(stat -c '%u:%g:%a' "$state")" = 0:0:700 || fail 'unexpected disk state directory'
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
# Early boot can consume input before the single-user prompt appears.
# Wait for a fresh acknowledgement, never a prompt from a previous boot.
for step in $(seq 1 25); do
    feed "/bin/echo KIT_READY_$nonce"
    for tick in $(seq 1 6); do
        sleep 1
        ready=$(matches "KIT_READY_$nonce")
        if [ -n "$ready" ]; then break 2; fi
    done
done
test -n "$ready" || fail 'guest shell did not acknowledge the session'
echo "$ready"
for line in '/sbin/mount -P 1' '/usr/libexec/init_data_protection' '/sbin/mount -P 2'; do
    feed "$line"
    sleep 1
done
feed "/sbin/mount -uw /System/Volumes/Data && /bin/echo DATA_READY_$nonce"
receipt "DATA_READY_$nonce" 45
# Long bursts on a freshly booted serial console can overrun the tty queue.
# Encode bytes once. Keep each command short, wait for a unique receipt after
# at most four lines, then verify the decoded file before running anything.
file=/private/var/tmp/kit-$nonce.sh
expected=$(sha256sum "$transaction" | cut -d ' ' -f1)
gzip -c "$transaction" > "$state/transaction-$nonce.gz"
base64 "$state/transaction-$nonce.gz" > "$state/transaction-$nonce.txt"
feed "f=$file"
feed ': > "$f.b64"'
feed "/bin/echo TX_START_$nonce"
receipt "TX_START_$nonce" 60
count=0
while IFS= read -r line || [ -n "$line" ]; do
    case "$line" in *[!A-Za-z0-9+/=]*) fail 'invalid encoded line';; esac
    test "${#line}" -le 80 || fail 'base64 needs line wrapping'
    feed "echo '$line' >> \"\$f.b64\""
    count=$((count + 1))
    if [ $((count % 4)) = 0 ]; then
        feed "/bin/echo TX_${count}_$nonce"
        receipt "TX_${count}_$nonce" 60
    fi
done < "$state/transaction-$nonce.txt"
feed '/usr/bin/base64 -D -i "$f.b64" -o "$f.gz" && /usr/bin/gzip -dc "$f.gz" > "$f"'
feed 'h=$(/usr/bin/shasum -a 256 "$f"); h=${h%% *}'
feed "if [ \"\$h\" = $expected ]; then /bin/sh -eu \"\$f\"; rc=\$?; else rc=90; fi"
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
for provider in yudi_scanout yudi_dma16; do
    test "$(cat "/sys/module/$provider/refcnt")" = 0 || fail "provider still busy: $provider"
    rmmod "$provider"
done
sync
echo "YUDI_GUEST_INSTALLED $nonce"
