#!/system/bin/sh
# Called only after an explicit request to halt this exact hosted guest.
set -eu
test "$#" = 3
root=$1
disk=$2
test "$(cat "$root/GRAPHICS")" = native
test "$(id -u)" = 0
test "$(cat /sys/module/xnu/parameters/disk)" = "$disk"
test "$(cat /sys/module/xnu/parameters/console_in)" = "$disk.yudi/console"
test "$(cat /sys/module/firmware_class/parameters/path)" = "$root/firmware"
test "$(cat "$root/WORK-DISK")" = "$disk"
test -f "$disk.yudi/console"
test ! -L "$disk.yudi/console"
stamp() { awk '{sub(/^[0-9]+ [(].*[)] /, "");print $20}' "/proc/$1/stat"; }
arg() { dd if="/proc/$1/cmdline" bs=16384 count=1 2>/dev/null | tr '\000' '\n' | grep -Fqx "$2"; }
# A worker can exit between stat and cmdline. Bound the procfs read:
# REC toybox tr can spin on an inherited dead process descriptor.
worker() {
    pid=$(cat "$b.$1.pid") || return 1
    case "$pid" in ''|*[!0-9]*) return 1;; esac
    test -f "/proc/$pid/stat" && test "$(stamp "$pid")" = "$(cat "$b.$1.starttime")" && arg "$pid" "$root/$2"
}
test "$3" = "zero-diag-recovery-$(cat /proc/sys/kernel/random/boot_id)-$PPID"
b=$disk.yudi/visible-ab/$3
test "$(cat "$b.boot-id")" = "$(cat /proc/sys/kernel/random/boot_id)"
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
# The owner reaps the exact workers and unloads after this positive receipt.
echo YUDI_GUEST_HALTED
