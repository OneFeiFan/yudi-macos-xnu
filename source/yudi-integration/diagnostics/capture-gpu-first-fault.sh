#!/system/bin/sh
set -eu

# Run on the Android host as root. The active workload stays with its runner.
# collect RUN_ID SESSION_TAG TIME_LIMIT_SECONDS
# phase RUN_ID LABEL active|idle
# note RUN_ID TEXT
# guest-fault RUN_ID TEXT
# pixels RUN_ID preflight|incident|sample LABEL
# stop RUN_ID
root=/data/local/tmp/xnu-native-e2e-test
pixel_collector=$(dirname "$0")/capture-gpu-first-frame.sh
instances=/sys/kernel/tracing/instances
kgsl=/sys/class/kgsl/kgsl-3d0
pool=/sys/module/yudi_dma16/parameters

die() { printf '%s\n' "$*" >&2; exit 1; }
identifier() {
    case "$1" in ''|-*|*[!a-zA-Z0-9_-]*) die "Invalid identifier: $1";; esac
}
uptime_now() { cut -d ' ' -f 1 /proc/uptime; }

[ "$#" -ge 2 ] || die "Usage: $0 collect|phase|note|guest-fault|pixels|stop RUN_ID ..."
mode=$1
id=$2
identifier "$id"
out=$root/first-fault/$id
trace=$instances/yudi-first-fault-$id
shift 2

case "$mode" in
phase)
    [ "$#" -eq 2 ] || die 'Expected LABEL active|idle'
    identifier "$1"
    case "$2" in active|idle) ;; *) die 'Expected active or idle';; esac
    [ -f "$out/ready" ] && [ ! -f "$out/finished" ] || die 'Collector is not running'
    printf 'phase=%s expect_frames=%s\n' "$1" "$2" > "$trace/trace_marker"
    printf '%s %s\n' "$1" "$2" > "$out/phase.next"
    mv "$out/phase.next" "$out/phase"
    exit
    ;;
note|guest-fault)
    [ "$#" -eq 1 ] || die 'Expected a single event string'
    [ -f "$out/ready" ] && [ ! -f "$out/finished" ] || die 'Collector is not running'
    stamp=$(uptime_now)
    printf '%s %s %s\n' "$stamp" "$mode" "$1" >> "$out/guest-events.log"
    printf '%s %s\n' "$mode" "$1" > "$trace/trace_marker"
    if [ "$mode" = guest-fault ] && (set -C; printf '%s\n' "$stamp" > "$out/guest-fault") 2>/dev/null; then
        if [ -r "$pixel_collector" ]; then
            nohup sh "$pixel_collector" "$out" first-frame > "$out/first-frame.launch.log" 2>&1 < /dev/null &
        fi
    fi
    exit
    ;;
pixels)
    case "${1:-}" in
    preflight|incident)
        [ "$#" -eq 1 ] || die 'Expected preflight or incident'
        case "$1" in preflight) kind=pixel-preflight ;; incident) kind=first-frame ;; esac
        ;;
    sample)
        [ "$#" -eq 2 ] || die 'Expected sample LABEL'
        identifier "$2"
        kind=pixel-sample-$2
        ;;
    *) die 'Expected preflight|incident|sample LABEL' ;;
    esac
    [ -f "$out/ready" ] && [ ! -f "$out/finished" ] || die 'Collector is not running'
    [ -r "$pixel_collector" ] || die 'Pixel collector unavailable'
    if [ "$kind" = first-frame ]; then
        [ -f "$out/guest-fault" ] || [ -f "$out/incident" ] || die 'No incident reported'
    fi
    sh "$pixel_collector" "$out" "$kind"
    cat "$out/$kind/status.log"
    exit
    ;;
stop)
    [ "$#" -eq 0 ] || die 'Unexpected stop arguments'
    [ -f "$out/ready" ] || die 'Collector was not armed'
    touch "$out/stop"
    exit
    ;;
collect) ;;
*) die "Unknown mode: $mode";;
esac

[ "$#" -eq 2 ] || die 'Expected SESSION_TAG TIME_LIMIT_SECONDS'
identifier "$1"
duration=$2
case "$duration" in ''|*[!0-9]*) die 'Expected numeric time limit';; esac
[ "$duration" -ge 2 ] && [ "$duration" -le 3600 ] || die 'Time limit must be between 2 and 3600 seconds'
# The optional directory contains SESSION_TAG.host.log, .frames.csv, etc.
session_dir=${YUDI_GPU_DIAG_SESSION_DIR:-$root/visible-ab}
case "$session_dir" in /*) ;; *) die 'Expected an absolute session directory';; esac
case "$session_dir" in *[[:cntrl:]]*) die 'Invalid session directory';; esac
session=${session_dir%/}/$1
trace_kb=${YUDI_GPU_DIAG_TRACE_KB:-4096}
case "$trace_kb" in 4096|12288) ;; *) die 'Expected 4096 or 12288 KiB per CPU';; esac
faultcount=$kgsl/snapshot/faultcount

proc_start() {
    # The name field may contain spaces and parentheses.
    sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null | cut -d ' ' -f 20
}
fd_count() { ls -1 "/proc/$1/fd" 2>/dev/null | wc -l; }
deadline_after() { awk -v t="$(uptime_now)" -v seconds="$1" 'BEGIN { print int(t + seconds) }'; }
whole_uptime() { cut -d . -f 1 /proc/uptime; }

host=$(cat "$session.host.pid")
display_log=$session.bridge.log
if [ -s "$session.native.pid" ] && [ ! -e "$session.bridge.pid" ] &&
   grep -q '^YUDI_PANEL_STARTED$' "$session.native.log"; then
    bridge=$(cat "$session.native.pid")
    case "$bridge" in ''|*[!0-9]*) die 'Invalid panel PID' ;; esac
    [ "$(proc_start "$bridge")" = "$(cat "$session.native.starttime")" ] || die 'Panel changed'
    display_log=$session.native.log
else
    bridge=$(cat "$session.bridge.pid")
fi
case "$host:$bridge" in *[!0-9:]*|:*|*:) die 'Invalid host or bridge PID';; esac
host_start=$(proc_start "$host")
bridge_start=$(proc_start "$bridge")
[ -n "$host_start" ] && [ -n "$bridge_start" ] || die 'Current host and bridge processes are required'
[ -r "$faultcount" ] && [ -r "$session.frames.csv" ] && [ -r "$session.host.log" ] || die 'Missing host telemetry'
mkdir -p "$root/first-fault"
mkdir "$out" || die "Run ID already used: $id"
mkdir "$trace" || die "Could not create trace instance: $trace"

finish() {
    printf '0\n' > "$trace/tracing_on"
    cat "$trace/trace" > "$out/kgsl.trace"
    for stats in "$trace"/per_cpu/cpu*/stats; do
        [ -r "$stats" ] || continue
        printf '%s\n' "${stats%/stats}"
        cat "$stats"
    done > "$out/percpu.log"
    dmesg | tail -n 750 > "$out/kernel.tail"
    tail -n 800 "$session.host.log" > "$out/host.tail" || echo 'host tail unavailable' >> "$out/probes.log"
    tail -n 250 "$display_log" > "$out/bridge.tail"
    tail -n 500 "$session.frames.csv" > "$out/frames.tail.csv"
    logcat -b main -b system -d -t 700 -s MiuiSentinel:D MiuiSentinelService:D > "$out/sentinel.tail" 2>&1 || true
    printf '%s\n' "$(uptime_now)" > "$out/finished"
    # Prevent abandoned trace instances from holding kernel memory.
    rmdir "$trace"
}

printf '0\n' > "$trace/tracing_on"
trap 'printf "0\n" > "$trace/tracing_on" 2>/dev/null || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
printf '%s\n' "$trace_kb" > "$trace/buffer_size_kb"
printf 'boot\n' > "$trace/trace_clock"
printf '1\n' > "$trace/options/overwrite"
printf 'idle idle\n' > "$out/phase"

event() {
    path=$trace/events/$1/$2
    if [ ! -r "$path/format" ]; then
        printf 'missing %s/%s\n' "$1" "$2" >> "$out/probes.log"
        return 1
    fi
    if [ "$#" -eq 3 ] && ! printf '%s\n' "$3" > "$path/filter"; then
        printf 'invalid filter %s/%s %s\n' "$1" "$2" "$3" >> "$out/probes.log"
        return 1
    fi
    printf '1\n' > "$path/enable"
    printf 'enabled %s/%s %s\n' "$1" "$2" "${3:-}" >> "$out/probes.log"
}
for name in kgsl_issueibcmds adreno_cmdbatch_submitted adreno_cmdbatch_retired adreno_cmdbatch_fault adreno_gpu_fault kgsl_mmu_pagefault adreno_preempt_trigger adreno_preempt_done; do
    event kgsl "$name" || die "Required KGSL tracepoint unavailable: $name"
done
for name in kgsl_context_create kgsl_context_destroy adreno_cmdbatch_recovery kgsl_pwr_set_state kgsl_pwrlevel; do
    event kgsl "$name" || true
done
event kgsl kgsl_gen7_irq_status 'status & 294781696' || true
event kgsl kgsl_regwrite 'offset == 0x8a0' || true
irq=$(awk '/kgsl_3d0_irq/ { sub(/:$/, "", $1); print $1; exit }' /proc/interrupts)
if [ -n "$irq" ]; then
    event irq irq_handler_entry "irq == $irq" || true
    event irq irq_handler_exit "irq == $irq" || true
else
    printf 'missing kgsl_3d0_irq in /proc/interrupts\n' >> "$out/probes.log"
fi
event signal signal_generate "sig == 9 && (pid == $host || pid == $bridge)" || true
event sched sched_process_exit "pid == $host || pid == $bridge" || true
event oom mark_victim || true

# These low-rate histograms expose faults before a KGSL snapshot updates.
watch_fault_event() {
    local path=$trace/events/kgsl/$1
    if [ -r "$path/hist" ] && printf 'hist:keys=common_pid\n' > "$path/trigger"; then
        printf 'enabled immediate fault counter kgsl/%s\n' "$1" >> "$out/probes.log"
    else
        printf 'missing immediate fault counter kgsl/%s\n' "$1" >> "$out/probes.log"
    fi
}
fault_hits() {
    local path=$trace/events/kgsl/$1/hist
    [ -r "$path" ] || return 0
    awk '$1 == "Hits:" { print $2; exit }' "$path"
}
watch_fault_event kgsl_mmu_pagefault
watch_fault_event adreno_gpu_fault

# Snapshot support is optional. One event owns the immediate pre-fault copy
# while the live ring retains later recovery and possible IOMMU events.
if [ -r "$trace/snapshot" ] &&
   printf 'snapshot:1\n' > "$trace/events/kgsl/adreno_gpu_fault/trigger"; then
    printf 'enabled first KGSL fault snapshot\n' >> "$out/probes.log"
else
    printf 'missing kernel snapshot; live ring kept until userspace observes fault\n' >> "$out/probes.log"
fi

# Each append-only log has its own device:inode:size and byte cursor. Keep
# the observed size separately so losing even an incomplete line is detected.
log_stat() { stat -Lc '%d:%i:%s' "$1"; }
scan_log() {
    local file=$1 previous=$2 cursor=$3 dest=$4 current size base
    current=$(log_stat "$file") || { echo "$file unavailable" >> "$out/telemetry-loss.log"; return 1; }
    size=${current##*:}
    if [ "${current%:*}" != "${previous%:*}" ]; then
        echo "$file replaced" >> "$out/telemetry-loss.log"
        return 1
    fi
    if [ "$size" -lt "${previous##*:}" ]; then
        echo "$file truncated" >> "$out/telemetry-loss.log"
        return 1
    fi
    log_meta=$current
    log_cursor=$cursor
    [ "$size" -gt "${previous##*:}" ] || return 0

    # Start with the preceding byte and discard its line. A partial record
    # already present at arm time must never be charged to the new run.
    # The extra LF makes the final unterminated record extend past the
    # snapshot. Leave its bytes on disk for the next poll, without a fixed
    # overlap limit. Account for bytes in the C locale, including UTF-8.
    base=$((cursor > 0 ? cursor - 1 : 0))
    log_cursor=$({
        tail -c "+$((base+1))" "$file" | head -c "$((size-base))"
        printf '\n'
    } | LC_ALL=C awk -v start="$base" -v pos="$cursor" -v end="$size" \
        -v kind="$dest" -v dest="$out/$dest" -v prior="$kernel_abandoned" '
        BEGIN { seen = start }
        {
            seen += length($0) + 1
            if (seen > end) next
            if (NR == 1 && pos > 0) { pos = seen; next }
            pos = seen
            if (kind == "flip-fault.log") {
                if (/^YUDI_PANEL_(KMS_ERROR|NEXT:|RETIRE:)/ || /GPU bridge: (vkWaitForFences VkResult=|scanout lease still held|failed flip retired|discarded serial=)/)
                    print >> dest
            } else if (kind == "ring-fault.log") {
                if (/(^|[[:space:]])renderer_error=1([[:space:]]|$)|renderer start failed|hostcall lost|device_open [(]client version / ||
                    /hostcall seq=[0-9]+ (.* )?(status=-[1-9][0-9]*|errno=[1-9][0-9]*)([[:space:]]|$)/ ||
                    /(^|[^[:alnum:]_])VK_ERROR_(DEVICE_LOST|OUT_OF_DEVICE_MEMORY)([^[:alnum:]_]|$)/)
                    print >> dest
            } else {
                row = $0
                sub(/^[[] *[0-9]+[.][0-9]+[]] +/, "", row)
                sub(/^fki: darwin console: +/, "", row)
                # A new IOSurface seed can precede a queued, blocked GPU writer.
                # Preserve it separately from a rejected frame or a failed flip.
                if (row ~ /^YUDI_PANEL_CONFLICT /) print >> (dest ".seed-events")
                if (row ~ /^YUDI_PANEL_REJECT / || row ~ /^YUDI_SCANOUT_REJECT sid=[0-9]+ /) print >> dest
                if (row !~ /^YUDI_SCANOUT_RETRY sid=[0-9]+ /) next
                if (row ~ / outcome=abandoned([[:space:]]|$)/) print >> dest
                else if (match(row, / abandoned=[1-9][0-9]*([[:space:]]|$)/) &&
                         substr(row, RSTART + 11, RLENGTH - 11) + 0 > prior)
                    print >> dest
            }
        }
        END {
            if (seen != end + 1) exit 1
            printf "%.0f\n", pos
        }
    ') || { echo "$file short or invalid read" >> "$out/telemetry-loss.log"; return 1; }
}
poll_logs() {
    if scan_log "$display_log" "$bridge_meta" "$bridge_cursor" flip-fault.log; then
        bridge_meta=$log_meta
        bridge_cursor=$log_cursor
    fi
    if scan_log "$session.host.log" "$host_meta" "$host_cursor" ring-fault.log; then
        host_meta=$log_meta
        host_cursor=$log_cursor
    fi
    if [ -n "$kernel_meta" ] && scan_log "$session.kernel.log" "$kernel_meta" "$kernel_cursor" scanout-fault.log; then
        kernel_meta=$log_meta
        kernel_cursor=$log_cursor
    fi
}

live_present_count() {
    tail -n 20 "$display_log" | awk '
        /^YUDI_PANEL_FLIP / { value=$NF; sub(/^flips=/, "", value) }
        /^source=/ {
            for (i = 1; i <= NF; i++) if ($i ~ /^presented=[0-9]+$/) {
                value = $i
                sub(/^presented=/, "", value)
            }
        }
        END { print value }'
}

baseline=$(cat "$faultcount")
bridge_meta=$(log_stat "$display_log")
bridge_cursor=${bridge_meta##*:}
host_meta=$(log_stat "$session.host.log")
host_cursor=${host_meta##*:}
kernel_meta=
kernel_cursor=0
kernel_abandoned=0
if [ -e "$session.kernel.log" ]; then
    kernel_meta=$(log_stat "$session.kernel.log")
    kernel_cursor=${kernel_meta##*:}
    # abandoned is cumulative for the display instance. Read its last
    # complete value once. Never replay historical rejection messages.
    kernel_abandoned=$(head -c "$kernel_cursor" "$session.kernel.log" |
        LC_ALL=C awk -v end="$kernel_cursor" '
            { seen += length($0) + 1 }
            seen <= end && /(^|fki: darwin console: )YUDI_SCANOUT_RETRY sid=[0-9]+ / {
                for (i = 1; i <= NF; i++)
                    if ($i ~ /^abandoned=[0-9]+$/) count = substr($i, 11)
            }
            END { printf "%.0f\n", count + 0 }
        ')
    printf 'kernel_log_offset=%s abandoned_baseline=%s\n' "$kernel_cursor" "$kernel_abandoned" >> "$out/probes.log"
    printf 'enabled scanout conflict abandonment at %s bytes\n' "$kernel_cursor" >> "$out/probes.log"
else
    printf 'missing session kernel log; scanout monitor disabled\n' >> "$out/probes.log"
fi
{
    printf 'session=%s host=%s host_start=%s bridge=%s bridge_start=%s faults=%s\n' "$session" "$host" "$host_start" "$bridge" "$bridge_start" "$baseline"
    printf 'uptime=%s host_log_offset=%s\n' "$(uptime_now)" "$host_cursor"
    cat /proc/sys/kernel/random/boot_id "$trace/trace_clock"
    date +%s
} > "$out/baseline.log"
printf '%s\n' "$session" "$bridge" "$bridge_start" > "$out/frame-source"
if [ -r "$pixel_collector" ]; then
    printf 'enabled first-frame capture helper, use pixels preflight to check source\n' >> "$out/probes.log"
else
    printf 'missing first-frame capture helper\n' >> "$out/probes.log"
fi
printf '1\n' > "$trace/tracing_on"
printf 'first_fault_collector_ready %s\n' "$id" > "$trace/trace_marker"
touch "$out/ready"

deadline=$(deadline_after "$duration")
phase=''
last_frame=''
last_presented=''
last_progress=0
reason=''
high_fd=0
while :; do
    # Also drain complete records appended between the last poll and stop.
    ending=0
    if [ -f "$out/stop" ] || [ "$(whole_uptime)" -ge "$deadline" ]; then ending=1; fi
    stamp=$(uptime_now)
    # /proc/uptime has two decimals. Prefix 1 to avoid octal 08/09.
    tick=$((${stamp%%.*} * 100 + 1${stamp#*.} - 100))
    configured_phase=$(cat "$out/phase")
    frame=$(tail -n 1 "$session.frames.csv")
    serial=$(printf '%s\n' "$frame" | cut -d , -f 2)
    # CSV is stdio-buffered. Only a valid increasing live present count
    # is additional progress; missing records do not reset the stall timer.
    presented=$(live_present_count)
    counter_regressed=0
    if [ -n "$presented" ]; then
        if [ -n "$last_presented" ] && [ "$presented" -lt "$last_presented" ]; then
            counter_regressed=1
        elif [ "$presented" != "$last_presented" ]; then
            last_progress=$tick
        fi
        last_presented=$presented
    fi
    if [ "$phase" != "$configured_phase" ] || [ "$serial" != "$last_frame" ]; then
        phase=$configured_phase
        last_frame=$serial
        last_progress=$tick
    fi
    faults=$(cat "$faultcount")
    fds=$(fd_count "$host")
    available=$(awk '/^MemAvailable:/ { print $2 }' /proc/meminfo)
    printf '%s phase="%s" faults=%s fd=%s available_kib=%s frame=%s\n' "$stamp" "$phase" "$faults" "$fds" "$available" "$frame" >> "$out/samples.log"
    for kind in pool_stats scanout_pool_stats video_pool_stats; do
        [ -r "$pool/$kind" ] || continue
        printf '%s %s %s\n' "$stamp" "$kind" "$(cat "$pool/$kind")" >> "$out/pools.log"
    done
    if [ "$fds" -ge 4500 ] && [ "$high_fd" -eq 0 ]; then
        high_fd=1
        printf 'host_fd_high pid=%s count=%s\n' "$host" "$fds" > "$trace/trace_marker"
        ls -l "/proc/$host/fd" > "$out/fd-high.log" 2>&1 || true
    fi
    poll_logs
    if [ "$(fault_hits kgsl_mmu_pagefault)" -gt 0 ]; then
        reason=iommu_fault
    elif [ "$faults" != "$baseline" ] || [ "$(fault_hits adreno_gpu_fault)" -gt 0 ]; then
        reason=kgsl_fault
    elif [ "$(proc_start "$host")" != "$host_start" ]; then
        reason=host_exited
    elif [ "$(proc_start "$bridge")" != "$bridge_start" ]; then
        reason=bridge_exited
    elif [ -s "$out/ring-fault.log" ]; then
        reason=ring_host_error
    elif [ -s "$out/scanout-fault.log" ]; then
        reason=scanout_incomplete
    elif [ -s "$out/flip-fault.log" ]; then
        reason=bridge_flip_fault
    elif [ -s "$out/telemetry-loss.log" ]; then
        reason=telemetry_lost
    elif [ "$counter_regressed" -eq 1 ]; then
        reason=presentation_counter_regressed
    elif [ -f "$out/guest-fault" ]; then
        reason=guest_reported_fault
    elif [ "$ending" -eq 1 ]; then
        break
    elif [ "${phase##* }" = active ] && [ "$((tick - last_progress))" -ge 800 ]; then
        # Scanning logs can outlive the active phase. Recheck only a
        # candidate stall, then resample immediately if its evidence is stale.
        fresh_presented=$(live_present_count)
        new_frame=$(tail -n 1 "$session.frames.csv" | awk -F, -v prev="$serial" '
            (NF == 5 || (NF==13 && $3=="panel" && $4==0 && $5==0)) && $1 ~ /^[0-9]+$/ && $2 ~ /^[0-9]+$/ && $2 + 0 > prev + 0 { print $2 }')
        now=$(whole_uptime)
        IFS= read -r fresh_phase < "$out/phase"
        if [ -n "$fresh_presented" ] && [ -n "$last_presented" ] &&
           [ "$fresh_presented" -lt "$last_presented" ]; then
            reason=presentation_counter_regressed
        elif [ -f "$out/guest-fault" ]; then
            reason=guest_reported_fault
        elif [ -f "$out/stop" ] || [ "$now" -ge "$deadline" ] ||
             [ "$fresh_phase" != "$phase" ] || [ -n "$new_frame" ] ||
             { [ -n "$fresh_presented" ] && [ "$fresh_presented" != "$last_presented" ]; }; then
            continue
        else
            reason=presentation_stalled
        fi
    elif [ "$(cat "$trace/tracing_on")" -ne 1 ]; then
        reason=unexpected_trace_stop
    fi
    [ -z "$reason" ] || break
    sleep 1
done

if [ -n "$reason" ]; then
    printf '%s %s\n' "$(uptime_now)" "$reason" > "$out/incident"
    printf 'first_fault_observed %s\n' "$reason" > "$trace/trace_marker"
    if [ -r "$trace/snapshot" ]; then
        cat "$trace/snapshot" > "$out/kgsl.snapshot"
    fi
    if [ -r "$pixel_collector" ]; then
        nohup sh "$pixel_collector" "$out" first-frame >> "$out/first-frame.launch.log" 2>&1 < /dev/null &
    fi
    sleep 2
    if [ -r "$pixel_collector" ]; then
        for n in $(seq 1 80); do
            [ ! -e "$out/first-frame/finished" ] || break
            sleep .25
        done
        if [ ! -e "$out/first-frame/finished" ]; then
            printf 'incomplete first-frame capture at collector finish\n' >> "$out/probes.log"
        fi
    fi
fi
finish
trap - EXIT
printf '%s\n' "$out"
