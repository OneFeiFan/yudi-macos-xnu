#!/system/bin/sh
set -eu
# The verified release wrapper always binds these paths together.
here=$(cd "$(dirname "$0")" && pwd)
repair=$here
runtime_dir=$here
endpoint=vgpu-daemon-m2v-fence
if [ -f "$here/GRAPHICS" ]; then
    test "$(cat "$here/GRAPHICS")" = b13
    endpoint=xm2v-hostcall
fi
modules_dir=$here/modules
s=${YUDI_STATE_DIR:?missing bound state directory}
test "$s" = "${YUDI_WORK_DISK:?missing bound work disk}.yudi" || exit 2
r=$s/visible-ab
case "${YUDI_RECOVERED_NETWORK:-0}" in
    0) ;;
    *) echo 'Legacy network helpers are unavailable. Use --network-dns when preparing a kit.' >&2; exit 2 ;;
esac
tag=${1:-zero-diag-launcher-$(cut -c1-8 /proc/sys/kernel/random/boot_id)-$(cut -d' ' -f1 /proc/uptime | tr -d '.')}
mode=${2:-observe}
consumer=${YUDI_CONSUMER:-com.anland.consumer}
case "$consumer" in
    com.anland.consumer|com.anland.consumer.yudisafefence) ;;
    *) echo 'Unsupported Anland application ID' >&2; exit 2 ;;
esac
case "$tag" in zero-diag-[a-z]*) : ;; *) printf '%s\n' 'STARTUP_FAILED invalid session tag' >&2; exit 2 ;; esac
case "$tag" in *[!a-zA-Z0-9_-]*) printf '%s\n' 'STARTUP_FAILED invalid tag characters' >&2; exit 2 ;; esac
recovery=0
case "$mode" in
    recovery)
        # Match the recovery-owned socket. Never switch an ordinary launch
        # based on a stale environment variable or a package on the tablet.
        test "$endpoint" = xm2v-hostcall
        test "$(getprop init.svc.recovery)" = running
        test -S /tmp/yudi-recovery-live/display.sock
        test -z "${YUDI_RECOVERY_SOCKET:-}"
        export YUDI_RECOVERY_SOCKET=/tmp/yudi-recovery-live/display.sock
        recovery=1
        mode=observe
        ;;
    observe) unset YUDI_RECOVERY_SOCKET ;;
    *) printf '%s\n' 'STARTUP_FAILED invalid observation mode' >&2; exit 2 ;; esac
mkdir -p "$s" "$r"
base=$r/$tag
test ! -e "$base.launcher.status" || { printf '%s\n' 'STARTUP_FAILED session tag already used' >&2; exit 2; }
exec 9>"$r/.start-live.lock"
flock -n 0 <&9 || { printf '%s\n' 'STARTUP_FAILED another launcher holds the lock' >&2; exit 3; }
stage=preconditions
host_ready=0
early_host=
record() {
    read -r now _ </proc/uptime
    printf 'uptime=%s stage=%s %s\n' "$now" "$stage" "$*" >> "$base.launcher.status"
}
finish() {
    code=$?
    # The early renderer is ours only until XNU has started. A failed
    # preflight must not leave a daemon holding the hostcall channel.
    if [ "$code" -ne 0 ] && [ -n "$early_host" ] && [ ! -d /sys/module/xnu ]; then
        started=$(cat "$base.host.starttime" 2>/dev/null || true)
        current=$(awk '{sub(/^[0-9]+ [(].*[)] /, ""); print $20}' "/proc/$early_host/stat" 2>/dev/null || true)
        if [ -n "$started" ] && [ "$started" = "$current" ]; then
            kill -TERM "$early_host" 2>/dev/null || true
        fi
    fi
    record "event=launcher_exit exit_code=$code"
}
fail() { record "event=failed reason=$*"; printf 'STARTUP_FAILED stage=%s %s\n' "$stage" "$*" >&2; exit 1; }
require() {
    reason=$1
    shift
    "$@" || fail "$reason"
}
launch() {
    role=$1
    logfile=$2
    shift 2
    # The recovery session may return to the menu before the diagnostic
    # timeouts expire. Keep each pipeline and its timeout child identifiable.
    case "$recovery:$role" in
        1:kernel|1:watch|1:pool) set -- setsid "$@" ;;
    esac
    rm -f "$base.$role.pid" "$base.$role.starttime"
    nohup sh "$repair/run-startup-worker.sh" "$base" "$role" "$@" >> "$logfile" 2>&1 < /dev/null &
    supervisor=$!
    printf '%s\n' "$supervisor" > "$base.$role.supervisor.pid"
    for tick in $(seq 1 50); do
        test -s "$base.$role.pid" && break
        kill -0 "$supervisor" 2>/dev/null || break
        sleep .1
    done
    require "$role did not publish its worker PID" test -s "$base.$role.pid"
    record "event=launched role=$role supervisor=$supervisor pid=$(cat "$base.$role.pid")"
}
start_host() {
    ready_line='serving /dev/xnu-hostcall'
    if [ -f "$here/GRAPHICS" ]; then ready_line='M2V multi-session endpoint ready'; fi
    stage=host
    record "event=host_start order=$1"
    launch host "$base.host.log" sh "$here/host-runtime.sh" "$runtime_dir" host
    hp=$(cat "$base.host.pid")
    if [ "$1" = before_insmod ]; then early_host=$hp; fi
    for tick in $(seq 1 300); do
        kill -0 "$hp" 2>/dev/null || fail 'host exited before readiness'
        if grep -Fq "$ready_line" "$base.host.log"; then
            host_ready=1
            record "event=host_ready pid=$hp"
            return 0
        fi
        sleep .1
    done
    fail 'host did not become ready'
}
trap finish EXIT
record "event=launcher_start pid=$$ boot_id=$(cat /proc/sys/kernel/random/boot_id)"
require 'xnu module is already loaded' test ! -d /sys/module/xnu
require 'session start file already exists' test ! -e "$base.start"
if [ "$endpoint" = xm2v-hostcall ]; then
    require 'B13 system DMA heap is absent' test -c /dev/dma_heap/system
    require 'B13 system DMA heap is unreadable' test -r /dev/dma_heap/system
fi
if [ ! -d /sys/module/yudi_dma16 ]; then
    insmod "$modules_dir/yudi_dma16.ko" || fail 'display module yudi_dma16 failed to load'
fi
if [ ! -d /sys/module/yudi_scanout ]; then
    insmod "$modules_dir/yudi_scanout.ko" || fail 'display module yudi_scanout failed to load'
fi
require 'page-group provider is unavailable' test -r /sys/module/yudi_dma16/parameters/pressure_epoch
require 'runtime directory is missing' test -d "$runtime_dir"
require 'runtime host executable is missing' test -x "$runtime_dir/bin/$endpoint"
require 'runtime bridge executable is missing' test -x "$runtime_dir/bin/display-bridge"
require 'runtime host launcher is missing' test -x "$here/host-runtime.sh"
require 'runtime bridge launcher is missing' test -x "$here/bridge-runtime.sh"
record "event=disk_identity value=$(stat -c '%i,%s,%Y' "${YUDI_WORK_DISK:?missing bound disk}")"
stage=consumer
record event=stage_start
surface_ready() {
    dumpsys SurfaceFlinger --list |
        grep -F 'SurfaceView' | grep -F "$consumer/" |
        grep -v '!handle' | grep -q .
}
if [ "$recovery" = 1 ]; then
    require 'recovery consumer unavailable' test -S "$YUDI_RECOVERY_SOCKET"
    record event=native_consumer_ready
else
    require 'consumer force-stop failed' am force-stop "$consumer"
    require 'consumer launch failed' am start -W -n "$consumer/com.anland.consumer.MainActivity" --es socket_path /data/local/tmp/display_daemon.sock
    for i in $(seq 1 80); do
        surface_ready && break
        sleep .25
    done
    surface_ready || fail 'consumer framebuffer did not become ready'
fi
# REC changes the firmware search path at XNU launch. Bring up only the
# opted-in radio here. Failure must leave the offline desktop usable.
if [ "$recovery" = 1 ] && [ -f "$here/rec-wifi/auto.sh" ]; then
    export YUDI_REC_SCAN=0
    if [ -f "$here/WIFI-ONCE" ]; then export YUDI_REC_SCAN=1; fi
    if timeout 48 sh "$here/rec-wifi/auto.sh" > "$base.wifi.log" 2>&1; then
        record event=wifi_ready
    else
        record "event=wifi_unavailable status=$?"
    fi
fi
stage=trace
record event=stage_start
trace=/sys/kernel/tracing/instances/$tag
mkdir "$trace"
printf '0\n' > "$trace/tracing_on"
printf '256\n' > "$trace/buffer_size_kb"
printf 'boot\n' > "$trace/trace_clock"
for event in kgsl_context_create kgsl_context_destroy adreno_cmdbatch_fault adreno_gpu_fault adreno_cmdbatch_retired adreno_cmdbatch_submitted kgsl_issueibcmds kgsl_mmu_pagefault adreno_preempt_trigger adreno_preempt_done; do
    printf '1\n' > "$trace/events/kgsl/$event/enable"
done
printf '1\n' > "$trace/tracing_on"
printf '%s\n' "$trace" > "$base.trace-path"
cut -d ' ' -f1 /proc/uptime > "$base.start"
cat /proc/sys/kernel/random/boot_id > "$base.boot-id"
stage=capture
record event=stage_start
if [ "$recovery" = 1 ]; then
    launch kernel "$base.kernel.log" sh "$repair/capture-startup-kernel.sh" recovery "$tag"
else
    kernel_seconds=600
    if [ "$endpoint" = xm2v-hostcall ]; then kernel_seconds=3600; fi
    launch kernel "$base.kernel.log" sh "$repair/capture-startup-kernel.sh" "$kernel_seconds"
fi
launch watch "$base.watch.log" sh "$repair/watch-iosurface-import.sh" "$tag" "$trace" "$mode" 600
marker="YUDI_STARTUP_CAPTURE_READY $tag"
printf '<6>%s\n' "$marker" > /dev/kmsg
for tick in $(seq 1 100); do
    if test -s "$base.watch.ready" && grep -Fq "$marker" "$base.kernel.log"; then break; fi
    sleep .1
done
require 'watcher did not receive kernel readiness marker' test -s "$base.watch.ready"
grep -Fq "$marker" "$base.kernel.log" || fail 'raw kernel collector did not receive readiness marker'
require 'kernel collector exited before module loading' kill -0 "$(cat "$base.kernel.pid")"
require 'watcher exited before module loading' kill -0 "$(cat "$base.watch.pid")"
record event=capture_ready
launch pool "$base.pool.log" sh "$repair/pool-watch.sh" "$tag" "$trace"
# Built-in FKI publishes hostcall independently of xnu.ko. Let KGSL reserve
# its VA and the daemon open that channel before WindowServer can request
# Metal. Some hosts register hostcall only during insmod.
if [ -r /sys/class/misc/xnu-hostcall/dev ]; then
    start_host before_insmod
fi
stage=insmod
record event=stage_start
launch insmod "$base.boot.log" sh "$repair/boot-probe.sh" desktop
for tick in $(seq 1 100); do
    if test -r /sys/class/misc/xnu-hostcall/dev && test -r /sys/class/misc/xnufb/dev; then break; fi
    kill -0 "$(cat "$base.insmod.pid")" 2>/dev/null || fail 'insmod exited before device registration'
    sleep .1
done
require 'xnu-hostcall device was not registered' test -r /sys/class/misc/xnu-hostcall/dev
require 'xnufb device was not registered' test -r /sys/class/misc/xnufb/dev
if [ "$host_ready" -eq 0 ]; then start_host after_insmod; fi
require 'host exited before bridge startup' kill -0 "$hp"
stage=bridge
record event=stage_start
launch bridge "$base.bridge.log" sh "$here/bridge-runtime.sh" "$runtime_dir" "$tag"
if [ "$recovery" = 0 ] && [ -f "$here/network/dns" ]; then
    stage=network
    launch net "$base.net.log" sh "$here/network/runtime.sh"
fi
stage=ready
record event=launcher_ready
cat "$base.start" "$base.host.pid" "$base.bridge.pid"
