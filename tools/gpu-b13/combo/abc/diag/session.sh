set -eu
[ "$(id -u)" = 0 ] && [ "$(getprop ro.product.device)" = yudi ] || exit 91
d=/data/local/tmp/xnu-native-e2e-test
disk=@DISK@
E=$disk.yudi
ep=$E/visible-ab
t=/data/local/tmp/yudi-combo-ring-@TAG@
s=@SESSION@
run=combo-ring-@TAG@
out=$d/first-fault/$run
b=$ep/$s
c=@CONSUMER@
q=$t/diag
cap=$q/capture-gpu-first-fault.sh
ringbin=@RELEASE@/bin/xm2v-hostcall
same_host() {
    # glibc entry through the kit loader. DMA16 and hostcall do not have fixed fd numbers.
    tr '\000' '\n' <"/proc/$hp/cmdline" | grep -Fxq "$ringbin" &&
    grep -Fq " $ringbin" "/proc/$hp/maps" &&
    ls -l "/proc/$hp/fd/" 2>/dev/null | grep -q ' -> /dev/xnu-hostcall$'
}
test "$(cat /sys/module/xnu/parameters/disk)" = "$disk"
test "$(cat /sys/module/xnu/parameters/console_in)" = "$E/console"
test "$(cat /sys/module/firmware_class/parameters/path)" = "@RELEASE@/firmware"
test "$(cat /sys/module/xnu/parameters/input_in)" = "$E/input"

export YUDI_GPU_DIAG_SESSION_DIR="$ep" YUDI_GPU_DIAG_TRACE_KB=12288
export YUDI_COMBO_RUN="$run" YUDI_GPU_DIAG_READER=@READER@
export YUDI_GPU_DIAG_CONSOLE="$E/console"
hp=$(cat "$t/pre-host")
bp=$(cat "$t/pre-bridge")
boot=$(cat "$t/pre-boot")
for pid in "$hp" "$bp";do
    case "$pid" in ''|0*|*[!0-9]*) exit 93;; esac
    [ "$pid" -gt 1 ] && [ -r "/proc/$pid/stat" ] || exit 93
done
[ "$hp" != "$bp" ] && [ "$hp" = "$(cat "$b.host.pid")" ] &&
[ "$bp" = "$(cat "$b.bridge.pid")" ] && [ -n "$boot" ] &&
[ "$boot" = "$(cat /proc/sys/kernel/random/boot_id)" ] &&
[ "$boot" = "$(cat "$b.boot-id")" ] &&
same_host &&
tr '\000' '\n' <"/proc/$bp/cmdline" | grep -Fxq "@RELEASE@/bin/display-bridge" || exit 93
[ ! -e "$out/incident" ] && [ ! -e "$out/guest-fault" ] && [ ! -e "$out/finished" ] || exit 42
if [ -e "$out/ready" ];then
    hs=$(sed 's/^.*) //' "/proc/$hp/stat" | cut -d' ' -f20)
    bs=$(sed 's/^.*) //' "/proc/$bp/stat" | cut -d' ' -f20)
    grep -Fq "session=$b host=$hp host_start=$hs bridge=$bp bridge_start=$bs faults=" "$out/baseline.log" || exit 93
fi
preflight(){
    [ -e "$out/ready" ] && grep -q GPU_DIAGNOSTICS_READY "$t/arm.log" &&
    test -s "$out/pixel-preflight/before.csv" && test -s "$out/pixel-preflight/after.csv" &&
    grep -q ' anchor guest_epoch_s=' "$out/guest-events.log" && grep -q ' stream_ready source=' "$out/guest-events.log" &&
    [ -e "$out/pixel-preflight/finished" ] &&
    grep -q '^panel=captured' "$out/pixel-preflight/status.log" &&
    grep -Eq 'source_fd=.* captured' "$out/pixel-preflight/status.log" || exit 94
}
