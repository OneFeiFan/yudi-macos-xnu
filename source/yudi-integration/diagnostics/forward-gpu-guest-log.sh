#!/system/bin/sh
set -eu

# Run on Android as root, in a separate shell from the collecting process.
# follow RUN_ID SECONDS /path/to/capture-gpu-first-fault.sh
# Feed guest-command output to the console one line at a time, with a 0.25s pause.
# Run follow first and use the same RUN_ID for all commands.
# consume RUN_ID COLLECTOR accepts saved Android dmesg lines on stdin.
die() { printf '%s\n' "$*" >&2; exit 1; }
[ "$#" -eq 3 ] || [ "$#" -eq 4 ] || die "Expected follow|guest-command|guest-script|consume RUN_ID arguments"
mode=$1
id=$2
shift 2
case "$id" in ''|-*|*[!a-zA-Z0-9_-]*) die "Invalid run ID: $id";; esac
[ "${#id}" -le 48 ] || die 'Run ID is too long'

duration() {
    case "$1" in ''|*[!0-9]*) die 'Expected integer seconds';; esac
    [ "${#1}" -le 4 ] && [ "$1" -ge 5 ] && [ "$1" -le 3600 ] || die 'Expected 5–3600 seconds'
}

guest_script() {
    cat <<'YUDI_FIRST_FAULT_LOG_EOF'
#!/bin/sh
set -eu
exec >/dev/console
id=$1
seconds=$2
tmp=$(/usr/bin/mktemp -d /private/tmp/yudi-first-fault-log.XXXXXXXX)
source_pid=
timer_pid=
cleanup() {
    [ -z "$source_pid" ] || kill "$source_pid" 2>/dev/null || true
    [ -z "$timer_pid" ] || kill "$timer_pid" 2>/dev/null || true
    rm -f "$tmp/stream" "$0"
    rmdir "$tmp"
}
trap cleanup EXIT
trap '' HUP
trap 'exit 143' TERM
trap 'exit 130' INT
mkfifo "$tmp/stream"
predicate='((process == "WindowServer" OR process == "com.apple.WebKit.GPU")
AND subsystem == "org.yudi.m2v" AND category == "gpu-recovery"
AND (eventMessage BEGINSWITH "event=device_lost" OR eventMessage BEGINSWITH "event=vulkan_device_loss_reason"
OR eventMessage BEGINSWITH "event=recovery_begin" OR eventMessage BEGINSWITH "event=recovery_failed"
OR eventMessage BEGINSWITH "event=recovery_succeeded"))
OR (process == "WindowServer" AND (eventMessage CONTAINS "AccessRevoked"
OR (subsystem == "com.apple.coreanimation" AND eventMessage CONTAINS "timed out fence")
OR eventMessage BEGINSWITH "YUDI_SCANOUT_WRITE "
OR eventMessage BEGINSWITH "YUDI_RENDER_ARRAY "
OR eventMessage BEGINSWITH "YUDI_RENDER_TARGET "
OR eventMessage BEGINSWITH "event=render_rejected "
OR eventMessage BEGINSWITH "YUDI_RENDER_ABANDONED "
OR eventMessage BEGINSWITH "YUDI_COMP_NATIVE_ERROR "
OR eventMessage BEGINSWITH "YUDI_DARWIN_IB_LINEAGE "
OR eventMessage BEGINSWITH "YUDI_DARWIN_IB_EDGE "
OR eventMessage BEGINSWITH "XnuCpuMetal: setViewports"
OR eventMessage BEGINSWITH "XnuCpuMetal: setScissorRects"))
OR ((process == "WindowServer" OR process == "com.apple.WebKit.GPU")
AND (eventMessage BEGINSWITH "YUDI_HANDOFF_SURFACE "
OR eventMessage BEGINSWITH "YUDI_BOMAP "
OR eventMessage BEGINSWITH "YUDI_PRESSURE_TRIM "
OR eventMessage BEGINSWITH "YUDI_DARWIN_LOSS "))
OR (process == "mediaanalysisd" AND (eventMessage BEGINSWITH "YUDI_BOMAP "
OR eventMessage BEGINSWITH "YUDI_PRESSURE_TRIM "
OR eventMessage BEGINSWITH "YUDI_DARWIN_LOSS " OR eventMessage BEGINSWITH "YUDI_DARWIN_IB_LINEAGE "))
OR ((process == "WindowServer" OR process == "com.apple.WebKit.GPU" OR process == "mediaanalysisd")
AND (eventMessage BEGINSWITH "YUDI_DARWIN_CS_ACCESS "
OR eventMessage BEGINSWITH "YUDI_DARWIN_GROW_WITNESS "
OR eventMessage BEGINSWITH "YUDI_DARWIN_PIPELINE_WITNESS "
OR eventMessage BEGINSWITH "YUDI_BOMAP witness-v1 "
OR eventMessage BEGINSWITH "YUDI_DARWIN_COMMAND_PUBLISHED "
OR eventMessage BEGINSWITH "YUDI_DARWIN_PIPELINE_COMPANION "))
OR ((process == "WindowServer" OR process == "com.apple.WebKit.GPU" OR process == "mediaanalysisd")
AND subsystem == "org.yudi.m2v" AND category == "gpu-recovery"
AND eventMessage BEGINSWITH "event=local_submit_validation_lost ")'
probe="YUDI_GPU_RELAY_PROBE_$id"
predicate="$predicate OR (process == \"logger\" AND eventMessage == \"$probe\")"
printf 'YUDI_GUEST_LIVE %s anchor guest_epoch_s=%s guest_tz=%s\n' "$id" "$(/bin/date +%s)" "$(/bin/date +%z)"
/usr/bin/log stream --style compact --level info --predicate "$predicate" >"$tmp/stream" 2>/dev/null &
source_pid=$!
( /bin/sleep "$seconds"; kill "$source_pid" 2>/dev/null || true ) &
timer_pid=$!
# log stream may be silent on an idle desktop. Verify a real event can cross the stream.
( for pause in 1 2 3; do /bin/sleep "$pause"; /usr/bin/logger -t yudi-gpu "$probe" || true; done ) &
/usr/bin/awk -v run="$id" -v probe="$probe" '
function stream_ready(source) {
    if (!ready) { ready = 1; printf "YUDI_GUEST_LIVE %s stream_ready source=%s\n", run, source; fflush() }
}
/^[0-9][0-9][0-9][0-9]-/ {
    sub(/\r$/, "")
    if ($0 ~ /[[:space:]]logger\[/ && substr($0,length($0)-length(probe)+1) == probe) {
        stream_ready("logger_probe")
        next
    }
    process = ""
    for (i = 3; i <= 5 && i <= NF; i++) {
        if ($i ~ /^(WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd)\[[[:xdigit:]]+:[[:xdigit:]]+\]$/)
            process = $i
    }
    if (process == "") next
    event = ""
    detail = ""
    if (match($0, /YUDI_BOMAP [a-z][a-z-]* device=[^[:space:]]+ size=[0-9]+ status=0x[[:xdigit:]]+ cached=[0-9]+ evicted=[0-9]+ reclaimed=[0-9]+$/)) {
        event = "bomap"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /YUDI_PRESSURE_TRIM epoch=[0-9]+ source=(local|relay) cached=[0-9]+ cache_bytes=[0-9]+ retired=[0-9]+ retire_bytes=[0-9]+ pending=[0-9]+$/)) {
        event = "pressure_trim"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /YUDI_DARWIN_LOSS stage=[a-z-]+ dev=[^[:space:]]+ status=0x[[:xdigit:]]+( before=[0-9]+ observed=[0-9]+)?( ib_kind=[a-z0-9-]+ ib_root=[0-9]+ ib_level=[0-9]+ ib_packet=[01] ib_dword=[0-9]+ ib_header=0x[[:xdigit:]]+ ib_stream=0x[[:xdigit:]]+ ib_address=0x[[:xdigit:]]+ ib_bytes=[0-9]+)?$/)) {
        event = "submit_loss"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (process ~ /^(WindowServer|mediaanalysisd)\[/ && match($0, /YUDI_DARWIN_IB_LINEAGE v=1 dev=0x[[:xdigit:]]+ ib_root=[0-9]+ ib_level=[0-9]+( [a-z][a-z0-9_]*=[-[:alnum:]_,.]+)+$/) && RLENGTH <= 640) {
        event = "ib_lineage"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (process ~ /^WindowServer\[/ && match($0, /YUDI_DARWIN_IB_EDGE v=1 dev=0x[[:xdigit:]]+ ib_root=[0-9]+ ib_level=[0-9]+ ib_stream=0x[[:xdigit:]]+ bo_handle=0x[[:xdigit:]]+ parent_stream=0x[[:xdigit:]]+ parent_dword=[0-9]+ parent_header=0x[[:xdigit:]]+ parent_opcode=0x[[:xdigit:]]+$/) && RLENGTH <= 640) {
        event = "ib_edge"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /YUDI_DARWIN_CS_ACCESS( [a-z][a-z0-9_]*=[-[:alnum:]_,.:+]+)+$/) && RLENGTH <= 640) {
        event = "cs_access"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /YUDI_DARWIN_GROW_WITNESS( [a-z][a-z0-9_]*=[-[:alnum:]_,.:+]+)+$/) && RLENGTH <= 640) {
        event = "grow_witness"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /YUDI_DARWIN_PIPELINE_WITNESS( [a-z][a-z0-9_]*=[-[:alnum:]_,.:+]+)+$/) && RLENGTH <= 640) {
        event = "pipeline_witness"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /YUDI_BOMAP witness-v1( [a-z][a-z0-9_]*=[-[:alnum:]_,.:+]+)+$/) && RLENGTH <= 640) {
        event = "bomap_witness"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /YUDI_DARWIN_PIPELINE_COMPANION raw_iova=0x[[:xdigit:]]+ raw_bytes=[0-9]+ command_iova=0x[[:xdigit:]]+ backing_bytes=[0-9]+ first_offset=[0-9]+ reserved_bytes=[0-9]+$/)) {
        event = "pipeline_companion"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /YUDI_DARWIN_COMMAND_PUBLISHED role=(grow|empty-tes|pipeline) handle=0x[[:xdigit:]]+ iova=0x[[:xdigit:]]+ offset=[0-9]+ bytes=[0-9]+$/)) {
        event = "command_published"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /event=local_submit_validation_lost generation=[0-9]+ vk_queue=[0-9]+ serial=[0-9]+$/)) {
        event = "local_submit_validation_lost"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (process ~ /^WindowServer\[/ && match($0, /YUDI_COMP_NATIVE_ERROR epoch=[0-9]+ pass=[0-9]+ cb=[0-9]+ op=(set_pipeline|draw_primitives|draw_indexed_primitives) .* error=/)) {
        event = "composition_native_error"
        detail = " " substr($0, RSTART, 1600)
    } else if (process ~ /^WindowServer\[/ && match($0, /event=render_rejected seq=[0-9]+ .*error=/)) {
        event = "render_rejected"
        detail = " " substr($0, RSTART, 380)
    } else if (process ~ /^WindowServer\[/ && match($0, /YUDI_RENDER_ABANDONED cb=[^[:space:]]+ native_submit=0$/)) {
        event = "render_abandoned"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (process ~ /^mediaanalysisd\[/) {
        next
    } else if (match($0, /event=(device_lost|vulkan_device_loss_reason|recovery_begin|recovery_failed|recovery_succeeded)([[:space:]]|$)/)) {
        event = substr($0, RSTART + 6, RLENGTH - 6)
        sub(/[[:space:]]$/, "", event)
    }
    else if (process ~ /^WindowServer\[/ && /AccessRevoked/ && !access_revoked++)
        event = "access_revoked"
    else if (process ~ /^WindowServer\[/ && match($0, /timed out fence (0x)?[[:xdigit:]]+/)) {
        event = "ca_fence_timeout"
        detail = " fence=" substr($0, RSTART + 16, RLENGTH - 16)
    } else if (process ~ /^WindowServer\[/ && match($0, /YUDI_SCANOUT_WRITE sid=[0-9]+ seed=[0-9]+ t=[0-9]+\/[0-9]+ fp=[[:xdigit:]]+ lit=[0-9]+ w=[0-9]+ h=[0-9]+ pitch=[0-9]+ ok=[01]$/)) {
        event = "scanout_write"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (process ~ /^WindowServer\[/ && match($0, /YUDI_RENDER_ARRAY op=(viewports|scissors) count=[0-9]+$/)) {
        event = "render_array"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (process ~ /^WindowServer\[/ && match($0, /YUDI_RENDER_TARGET width=[0-9]+ height=[0-9]+ layers=[0-9]+ samples=[0-9]+ t=[0-9]+ ok=[01]$/)) {
        event = "render_target"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (process ~ /^WindowServer\[/ && /XnuCpuMetal: set(Viewports|ScissorRects)/) {
        event = "render_array_error"
        detail = /XnuCpuMetal: setViewports/ ? " op=viewports" : " op=scissors"
    } else if (match($0, /YUDI_HANDOFF_SURFACE op=[a-z_-]+ sid=[0-9]+ fmt=0x[[:xdigit:]]+ plane=[0-9]+ seed=[0-9]+ ok=[01] t=[0-9]+$/)) {
        event = "surface_handoff"
        detail = " " substr($0, RSTART, RLENGTH)
    }
    if (event == "") next
    stream_ready("event")
    terminal = (process ~ /^WindowServer\[/ && event == "recovery_failed")
    if (terminal) {
        if (terminal_seen++) next
    } else if (event == "scanout_write" || event == "surface_handoff" || event == "bomap" || event == "pressure_trim") {
        wall_second = $1 "T" substr($2, 1, 8)
        bucket = event == "bomap" && process ~ /^mediaanalysisd\[/ ? "media_bomap" : event
        if (wall_second != last_second[bucket]) { last_second[bucket] = wall_second; this_second[bucket] = 0 }
        if (this_second[bucket]++ >= 12) { dropped[bucket]++; next }
    } else if (event ~ /^(ib_lineage|ib_edge|cs_access|command_published|pipeline_companion|grow_witness|pipeline_witness|bomap_witness|local_submit_validation_lost)$/) {
        if (count[event]++ >= 16) { dropped[event]++; next }
    } else if (event ~ /^(ca_fence_timeout|render_array|render_array_error|render_target|submit_loss|render_rejected|render_abandoned|composition_native_error)$/) {
        if (count[event]++ >= 32) { dropped[event]++; next }
    } else if (recovery++ >= 64) { dropped["recovery"]++; next }
    printf "YUDI_GUEST_LIVE %s event guest_seq=%d guest_wall=%sT%s guest_process=%s guest_event=%s%s\n", \
           run, ++sequence, $1, $2, process, event, detail
    fflush()
}
END {
    if (ready) {
        for (kind in dropped)
            printf "YUDI_GUEST_LIVE %s dropped guest_event=%s count=%d\n", run, kind, dropped[kind]
        fflush()
    }
}' < "$tmp/stream"
if wait "$source_pid"; then result=0; else result=$?; fi
source_pid=
printf 'YUDI_GUEST_LIVE %s end log_stream_exit=%s\n' "$id" "$result"
YUDI_FIRST_FAULT_LOG_EOF
}

guest_command() {
    guest=/private/tmp/yudi-first-fault-log-$id.sh
    printf "cat > '%s' <<'YUDI_FIRST_FAULT_LOG_EOF'\n" "$guest"
    guest_script
    printf '%s\n' YUDI_FIRST_FAULT_LOG_EOF
    printf "/bin/sh '%s' '%s' '%s' </dev/null >/dev/null 2>/dev/console &\n" "$guest" "$id" "$1"
}

consume() {
    collector=$1
    [ -r "$collector" ] || die "Cannot read collector: $collector"
    awk -v run="$id" '
BEGIN { prefix = "fki: darwin console: YUDI_GUEST_LIVE " run " " }
# Guest log forwarding can trail the kernel read. Keep bounded, independent
# samples for each side. A slot collision can only lose evidence, never pair
# unrelated surfaces. Use the guest tick intervals, not printk arrival order.
function compare_sample(row, reading, stamp,   a,t,seed,n,k,shape,slot,fields_count,src,why) {
    if (fault || !anchored || ended) return
    fields_count = split(row,a," ")
    if (fields_count != 10 && !(reading && fields_count == 11)) return
    split(a[3],seed,"/")
    n = reading ? 5 : 4
    split(substr(a[n],3),t,"/")
    if (t[1]+0 > t[2]+0 || length(a[n+1]) != 11) return
    shape = a[n+3] " " a[n+4] " " a[n+5]
    k = a[2] " " seed[1] " " shape
    slot = (substr(a[2],5)+0) % 64
    if (reading && fields_count == 11) {
        split(substr(a[11],5),src,"/")
        if (length(src[1]) != 8 || length(src[2]) != 8) return
        if (seed[1] != ("seed=" seed[2])) why = "seed_changed"
        else if (("fp=" src[1]) != ("fp=" src[2])) why = "source_changed"
        else if (a[6] != ("fp=" src[1])) why = "slot_differs"
        if (why) {
            fault = 1
            printf "guest-fault guest_console_printk=%s guest_event=scanout_sample_changed %s %s %s read_%s seed_after=%s %s boundary=%s\n", stamp,k,a[4],a[11],a[6],seed[2],a[5],why
            fflush()
            return
        }
    }
    if (reading && seed[1] != ("seed=" seed[2])) return
    if (reading) {
        rk[slot]=k; begin[slot]=t[1]; rf[slot]=a[6]; serial[slot]=a[4]
        boundary[slot] = fields_count == 11 ? "before_copy" : "unknown"
    } else {
        wk[slot]=k; publish[slot]=t[2]; wf[slot]=a[5]
    }
    if (rk[slot] != k || wk[slot] != k || publish[slot]+0 > begin[slot]+0) return
    delete rk[slot]; delete wk[slot]
    if (rf[slot] == wf[slot]) return
    fault = 1
    printf "guest-fault guest_console_printk=%s guest_event=scanout_sample_changed %s %s write_%s read_%s published=%s copy_begin=%s boundary=%s\n", stamp,k,serial[slot],wf[slot],rf[slot],publish[slot],begin[slot],boundary[slot]
    fflush()
}
/^\[[[:space:]]*[0-9]+\.[0-9]+\][[:space:]]*fki: darwin console: YUDI_SCANOUT_READ sid=[0-9]+ seed=[0-9]+\/[0-9]+ serial=[0-9]+ t=[0-9]+\/[0-9]+ fp=[[:xdigit:]]+ lit=[0-9]+ w=[0-9]+ h=[0-9]+ pitch=[0-9]+( src=[[:xdigit:]]+\/[[:xdigit:]]+)?$/ {
    stamp = substr($0,2,index($0,"]")-2)
    gsub(/[[:space:]]/, "", stamp)
    compare_sample(substr($0,index($0,"YUDI_SCANOUT_READ ")),1,stamp)
    next
}
/^\[[[:space:]]*[0-9]+\.[0-9]+\]/ {
    start = index($0, prefix)
    if (!start || substr($0, 1, start - 1) !~ /^\[[[:space:]]*[0-9]+\.[0-9]+\][[:space:]]*$/) next
    clock = substr($0, 1, start - 1)
    gsub(/[][[:space:]]/, "", clock)
    message = substr($0, start + length(prefix))
    sub(/\r$/, "", message)
    action = "note"
    if (message ~ /^anchor guest_epoch_s=[0-9]+ guest_tz=[+-][0-9]+$/) {
        if (anchored++) next
    } else if (message ~ /^stream_ready source=(logger_probe|event)$/) {
        if (!anchored || ended || ready++) next
    } else if (message ~ /^event guest_seq=[0-9]+ guest_wall=[-0-9]+T[:.0-9]+([+-][0-9][0-9][0-9][0-9]|Z)? guest_process=(WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd)\[[[:xdigit:]]+:[[:xdigit:]]+\] guest_event=[a-z_]+( |$)/) {
        field_count = split(message, fields, " ")
        if (fields[4] ~ /^guest_process=mediaanalysisd\[/ && fields[5] !~ /^guest_event=(bomap|pressure_trim|submit_loss|ib_lineage|cs_access|command_published|pipeline_companion|grow_witness|pipeline_witness|bomap_witness|local_submit_validation_lost)$/) next
        seq = substr(fields[2], 11) + 0
        if (!anchored || seq <= previous || ended) next
        previous = seq
        # Capture at the first compositor timeout, even during a lock or
        # wake phase marked idle. Keep subsequent events for the timeline.
        if (fields[4] ~ /^guest_process=WindowServer\[/ &&
            (fields[5] == "guest_event=recovery_failed" ||
             (fields[5] == "guest_event=ca_fence_timeout" && field_count == 6 &&
              fields[6] ~ /^fence=(0x)?[[:xdigit:]]+$/))) {
            if (!fault++) action = "guest-fault"
        }
    } else if (message ~ /^dropped guest_event=[a-z_]+ count=[0-9]+$/) {
        if (!anchored || ended) next
    } else if (message ~ /^end log_stream_exit=[0-9]+$/) {
        if (!anchored || ended++) next
    } else {
        next
    }
    printf "%s guest_console_printk=%s %s\n", action, clock, message
    fflush()
    if (fields[4] ~ /^guest_process=WindowServer\[/ && fields[5] == "guest_event=scanout_write" &&
        match(message,/ YUDI_SCANOUT_WRITE sid=[0-9]+ seed=[0-9]+ t=[0-9]+\/[0-9]+ fp=[[:xdigit:]]+ lit=[0-9]+ w=[0-9]+ h=[0-9]+ pitch=[0-9]+ ok=1$/))
        compare_sample(substr(message,RSTART+1),0,clock)
}' | while IFS= read -r record; do
        action=${record%% *}
        sh "$collector" "$action" "$id" "${record#* }" || exit
    done
}

case "$mode" in
guest-script)
    [ "$#" -eq 1 ] || die 'Expected guest-script RUN_ID SECONDS'
    duration "$1"
    guest_script
    ;;
guest-command)
    [ "$#" -eq 1 ] || die 'Expected guest-command RUN_ID SECONDS'
    duration "$1"
    guest_command "$1"
    ;;
consume)
    [ "$#" -eq 1 ] || die 'Expected consume RUN_ID COLLECTOR'
    consume "$1"
    ;;
follow)
    [ "$#" -eq 2 ] || die 'Expected follow RUN_ID SECONDS COLLECTOR'
    duration "$1"
    timeout "$(($1 + 20))" dmesg -w | consume "$2"
    ;;
*) die "Unknown mode: $mode";;
esac

