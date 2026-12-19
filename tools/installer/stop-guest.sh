#!/system/bin/sh
# Called only after an explicit request to halt this exact hosted guest.
set -eu
test "$#" = 2
root=$1
disk=$2
endpoint=bin/vgpu-daemon-m2v-fence
if test -f "$root/GRAPHICS"; then
    test "$(cat "$root/GRAPHICS")" = b13
    endpoint=bin/xm2v-hostcall
fi
test "$(id -u)" = 0
test "$(cat /sys/module/xnu/parameters/disk)" = "$disk"
test "$(cat /sys/module/xnu/parameters/console_in)" = "$disk.yudi/console"
test "$(cat /sys/module/firmware_class/parameters/path)" = "$root/firmware"
test "$(cat "$root/WORK-DISK")" = "$disk"
test -f "$disk.yudi/console"
test ! -L "$disk.yudi/console"
stamp() { awk '{sub(/^[0-9]+ [(].*[)] /, "");print $20}' "/proc/$1/stat"; }
arg() { tr '\000' '\n' <"/proc/$1/cmdline" | grep -Fqx "$2"; }
worker() {
    pid=$(cat "$b.$1.pid") || return 1
    case "$pid" in ''|*[!0-9]*) return 1;; esac
    test -f "/proc/$pid/stat" && test "$(stamp "$pid")" = "$(cat "$b.$1.starttime")" && arg "$pid" "$root/$2"
}
found=
for f in "$disk.yudi/visible-ab"/zero-diag-*.insmod.pid; do
    test -f "$f" || continue
    b=${f%.insmod.pid}
    if worker insmod modules/xnu.ko; then test -z "$found"; found=$b; fi
done
test -n "$found" || { echo 'No matching live launcher' >&2; exit 1; }
b=$found
worker insmod modules/xnu.ko
loader=$pid
start=$(cut -d. -f1 /proc/uptime)
printf '\n/bin/sync && /sbin/shutdown -h now\n' >>"$disk.yudi/console"
# Require both a new successful halt and exit of this launcher's loader.
check_halt() {
    test ! -e "/proc/$loader" &&
    dmesg | awk -v s="$start" '/xnu: guest halted, run ended/{sub(/^.*\[/,"");if ($1+0>=s) ok=1} END{exit !ok}'
}
for i in $(seq 1 90); do check_halt && break; sleep 1; done
check_halt || { echo 'No clean halt receipt. Keeping the guest and disk intact.' >&2;exit 1; }
if test -f "$b.net.pid" && worker net network/runtime.sh; then
    for child in $(cat "/proc/$pid/task/$pid/children" 2>/dev/null || true); do
        if arg "$child" "$root/network/xnu-net"; then kill -TERM "$child"; fi
    done
fi
if worker bridge bin/display-bridge; then kill -TERM "$pid"; fi
if worker host "$endpoint"; then kill -TERM "$pid"; fi
for m in xnu yudi_scanout yudi_dma16;do
    test -d "/sys/module/$m" || continue
    for i in $(seq 1 15);do test "$(cat "/sys/module/$m/refcnt")" = 0 && break; sleep 1;done
    test "$(cat "/sys/module/$m/refcnt")" = 0
    rmmod "$m"
done
echo YUDI_GUEST_HALTED
