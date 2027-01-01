#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Native REC session. A running GPU worker can attach only after insmod.
set -eu
umask 077
here=$(cd -P "$(dirname "$0")" && pwd)
test "$#" = 2 && test "$2" = recovery
test "$(getprop init.svc.recovery)" = running
test "$(cat "$here/GRAPHICS")" = native
test -z "${YUDI_RECOVERY_SOCKET:-}"
export YUDI_RECOVERY_SOCKET=/tmp/yudi-recovery-live/display.sock
test -S "$YUDI_RECOVERY_SOCKET"
tag=$1
case "$tag" in zero-diag-recovery-*) ;; *) exit 2 ;; esac
case "$tag" in *[!a-zA-Z0-9_-]*) exit 2 ;; esac
test "$tag" = "zero-diag-recovery-$(cat /proc/sys/kernel/random/boot_id)-$PPID" || exit 2
repair=$here
modules_dir=$here/modules
s=${YUDI_STATE_DIR:?missing bound state}
test "$s" = "${YUDI_WORK_DISK:?missing bound disk}.yudi" || exit 2
r=$s/visible-ab
mode=observe
recovery=1
mkdir -p "$s" "$r"
base=$r/$tag
test ! -e "$base.launcher.status" || { printf '%s\n' 'STARTUP_FAILED session tag already used' >&2; exit 2; }
exec 9>"$r/.start-live.lock"
flock -n 0 <&9 || { printf '%s\n' 'STARTUP_FAILED another launcher holds the lock' >&2; exit 3; }
stage=preconditions
early_host=
record() {
    read -r now _ </proc/uptime
    printf 'uptime=%s stage=%s %s\n' "$now" "$stage" "$*" >> "$base.launcher.status"
}
finish() {
    code=$?
    # The early renderer is ours only until XNU has started. A failed
    # preflight must not leave a daemon holding the GPU channel.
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
    nohup sh "$repair/run-startup-worker.sh" "$base" "$role" "$@" >> "$logfile" 2>&1 < /dev/null 9>&- &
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
trap finish EXIT
record "event=launcher_start pid=$$ boot_id=$(cat /proc/sys/kernel/random/boot_id)"
require 'xnu module is already loaded' test ! -d /sys/module/xnu
require 'session start file already exists' test ! -e "$base.start"
if [ "$recovery" = 1 ]; then
    "$here/bin/yudi-rec-mem" launch "$here" --release-tail >> "$base.memory.log" || :
fi
require 'display DMA heap' test -r /dev/dma_heap/system
require 'missing native GPU worker' test -x "$here/bin/yudi-gpu"
require 'display bridge' test -x "$here/bin/display-bridge"
require 'missing native device node support' command -v mknod
if [ ! -d /sys/module/yudi_dma16 ]; then
    insmod "$modules_dir/yudi_dma16.ko" || fail 'display module yudi_dma16 failed to load'
fi
if [ ! -d /sys/module/yudi_scanout ]; then
    insmod "$modules_dir/yudi_scanout.ko" || fail 'display module yudi_scanout failed to load'
fi
require 'page-group provider is unavailable' test -r /sys/module/yudi_dma16/parameters/pressure_epoch
record "event=disk_identity value=$(stat -c '%i,%s,%Y' "${YUDI_WORK_DISK:?missing bound disk}")"
require 'recovery consumer unavailable' test -S "$YUDI_RECOVERY_SOCKET"
record event=native_consumer_ready
# The QCA firmware is visible only before boot-probe switches the search
# path. Arm the station and xnu0 without choosing a network. A failed radio
# must not block an offline desktop or keep the startup lock open.
if [ "$recovery" = 1 ] && [ -s "$here/WIFI-ONCE" ]; then
    stage=wifi
    record event=wifi_start
    if YUDI_REC_SCAN=1 timeout 48 sh "$here/rec-wifi/auto.sh" > "$base.wifi.log" 2>&1 9>&-; then
        record event=wifi_armed
    else
        record "event=wifi_unavailable status=$?"
    fi
    stage=preconditions
fi
# The keyboard cover gets its power from its driver, keys and pen pressure come
# over Bluetooth. The panel takes both as they appear, so nothing waits here and
# nothing they do can fail the desktop. Bluetooth stays up between sessions.
if [ "$recovery" = 1 ]; then
    for accessory in keyboard bt; do
        # Bluetooth stays, to bring the radio back if a part of it dies.
        if [ "$accessory" = bt ]; then action=keep; else action=start; fi
        setsid sh "$here/rec/yudi-$accessory.sh" "$action" > "$base.$accessory.log" 2>&1 < /dev/null 9>&- &
        record "event=accessory name=$accessory pid=$!"
    done
    # The battery for macOS and the brightness keys. Ends with the module.
    power=$here/rec/yudi-bt
    if [ ! -x "$power" ]; then
        power=/tmp/yudi-power
        cp "$here/rec/yudi-bt" "$power" && chmod 700 "$power" || power=
    fi
    if [ -n "$power" ]; then
        setsid "$power" power > "$base.power.log" 2>&1 < /dev/null 9>&- &
        record "event=accessory name=power pid=$!"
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
launch kernel "$base.kernel.log" sh "$repair/capture-startup-kernel.sh" recovery "$tag"
launch watch "$base.watch.log" sh "$repair/watch-iosurface-import.sh" "$tag" "$trace" "$mode" 600
marker_pos=$(( $(stat -c %s "$base.kernel.log") + 1 ))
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
stage=gpu
test ! -d /sys/module/yudi_gpu || fail 'GPU module already in use'
insmod "$modules_dir/yudi_gpu.ko" || fail 'GPU module rejected'
dev=$(cat /sys/class/misc/yudi-gpu/dev) || fail 'no GPU channel'
if [ ! -e /dev/yudi-gpu ]; then
    mknod -m 600 /dev/yudi-gpu c "${dev%:*}" "${dev#*:}" || test -c /dev/yudi-gpu || fail 'GPU node'
fi
test -c /dev/yudi-gpu && test ! -L /dev/yudi-gpu || fail 'invalid GPU node'
test "$(stat -c '%t:%T' /dev/yudi-gpu)" = "$(printf '%x:%x' "${dev%:*}" "${dev#*:}")" || fail 'GPU minor'
launch host "$base.host.log" "$here/bin/yudi-gpu"
hp=$(cat "$base.host.pid")
early_host=$hp
gpu_open() {
    test "$(readlink -f "/proc/$hp/exe")" = "$here/bin/yudi-gpu" || return 1
    channel=0; kgsl=0
    for fd in /proc/"$hp"/fd/*; do
        case "$(readlink "$fd" 2>/dev/null)" in
            /dev/yudi-gpu) channel=1 ;;
            /dev/kgsl-3d0) kgsl=1 ;;
        esac
    done
    test "$channel$kgsl" = 11
}
# yg_dev_open returns ENODEV until yudi_gpu_start in xnu.ko.
for tick in $(seq 1 60); do
    kill -0 "$hp" 2>/dev/null || fail 'GPU service exited before registration'
    if grep -Fxq 'yudi-gpu: waiting for guest registration' "$base.host.log"; then break; fi
    sleep .1
done
grep -Fxq 'yudi-gpu: waiting for guest registration' "$base.host.log" || fail 'GPU worker not armed'
test "$(readlink -f "/proc/$hp/exe")" = "$here/bin/yudi-gpu" || fail 'GPU worker identity'
record "event=gpu_waiting_guest pid=$hp"
stage=insmod
"$here/bin/yudi-rec-mem" host "$here" >> "$base.memory.log" || :
record event=stage_start
launch insmod "$base.boot.log" sh "$here/boot-probe.sh" desktop
for tick in $(seq 1 300); do
    kill -0 "$(cat "$base.insmod.pid")" 2>/dev/null || fail 'insmod exited'
    kill -0 "$hp" 2>/dev/null || fail 'GPU worker exited'
    if [ -r /sys/class/misc/xnufb/dev ] && gpu_open; then break; fi
    sleep .1
done
gpu_open || fail 'GPU service did not open the registered channel'
record "event=gpu_channel_open pid=$hp"
require 'missing display device' test -r /sys/class/misc/xnufb/dev
# A second KGSL opener (the Vulkan display bridge) can hold up the
# guest's first timestamp job. YgMagic and two open fds only prove that
# the transport exists. The accelerator announces itself after both its
# clock read and the CPU/GPU coherency checks, before any client needs it.
guest_gpu_state() {
    tail -c "+$marker_pos" "$base.kernel.log" | LC_ALL=C awk -v marker="$marker" '
        /^\[ *[0-9]+\.[0-9]+\] / {
            sub(/^\[ */, "")
            t = $0 + 0
            sub(/^[0-9]+\.[0-9]+\] /, "")
            sub(/\r$/, "")
            if ($0 == marker) { start=t; armed=1; next }
            if (!armed || t <= start) next
            if (/^YUDI_STARTUP_CAPTURE_READY / || /xnu: guest halted, run ended/) {
                state="ended"; exit
            }
            if ($0 !~ /^fki: darwin console: YudiGpu: /) next
            sub(/^fki: darwin console: YudiGpu: /, "")
            if (/^Adreno 07030002, [1-9][0-9]* MiB for programs$/) state="ready"
            else if (/^(Adreno |the first job did not end|the GPU does not see|no yudi-gpu on the host|0x[0-9a-f]+)/) {
                state="failed"; exit
            }
        }
        END { print state ? state : "pending" }'
}
stage=guest_gpu
guest_ready=0
for tick in $(seq 1 200); do
    kill -0 "$(cat "$base.insmod.pid")" || fail 'insmod exited before GPU ready'
    kill -0 "$(cat "$base.kernel.pid")" || fail 'GPU readiness collector exited'
    kill -0 "$hp" || fail 'GPU worker exited before GPU ready'
    case "$(guest_gpu_state)" in
        ready) guest_ready=1; break ;;
        pending) sleep .1 ;;
        *) fail 'guest accelerator failed before display' ;;
    esac
done
test "$guest_ready" = 1 || fail 'no guest GPU readiness in this session'
gpu_open && grep -q '^yudi-gpu: chip 07030002, 192 GiB at 0x1000000000,' "$base.host.log" ||
    fail 'GPU changed before display'
record event=guest_gpu_ready
stage=bridge
launch bridge "$base.bridge.log" sh "$here/bridge-runtime.sh" "$here" "$tag"
stage=ready
record event=launcher_ready
"$here/bin/yudi-rec-mem" owned "$here" >> "$base.memory.log" || :
cat "$base.start" "$base.host.pid" "$base.bridge.pid"
