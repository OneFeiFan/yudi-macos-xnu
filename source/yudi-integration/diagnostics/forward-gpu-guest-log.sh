#!/system/bin/sh
set -eu

# Run on Android as root, in a separate shell from the collecting process.
# follow RUN_ID SECONDS /path/to/capture-gpu-first-fault.sh
# Feed guest-command output to the console one line at a time, with a 0.25s pause.
# Run follow first and use the same RUN_ID for all commands.
# consume RUN_ID COLLECTOR accepts saved Android dmesg lines on stdin.
die() { printf '%s\n' "$*" >&2; exit 1; }
[ "$#" -eq 3 ] || [ "$#" -eq 4 ] || die "Expected follow|guest-command|compact-command|guest-script|consume RUN_ID arguments"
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
OR (subsystem == "com.apple.SkyLight" AND category == "default" AND (
    (process == "Finder" AND eventMessage BEGINSWITH "SLSTransaction decode timed out error ")
    OR (process == "WindowServer" AND eventMessage BEGINSWITH "transaction " AND eventMessage ENDSWITH " timed out")))
OR (process == "loginwindow" AND subsystem == "com.apple.loginUI" AND category == "Windows"
AND eventMessage BEGINSWITH "-[LUI2MultiWindowController prepareWindowsWithCompletion:]"
AND eventMessage ENDSWITH "timed out")
OR ((process == "Dock" OR process == "WindowManager" OR process == "CursorUIViewService")
AND subsystem == "com.apple.coreanimation" AND category == "Render"
AND eventMessage BEGINSWITH "fence tx observer " AND eventMessage CONTAINS "timed out after ")
OR (process == "WindowServer" AND (eventMessage CONTAINS "AccessRevoked"
OR (subsystem == "com.apple.coreanimation" AND eventMessage CONTAINS "timed out fence")
OR eventMessage BEGINSWITH "YUDI_WINDOW_ROOT "
OR eventMessage BEGINSWITH "YUDI_WINDOW_SAMPLE "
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
OR eventMessage BEGINSWITH "YUDI_COMMAND_UPLOAD "
OR eventMessage BEGINSWITH "YUDI_DARWIN_PIPELINE_COMPANION "))
OR ((process == "WindowServer" OR process == "com.apple.WebKit.GPU" OR process == "mediaanalysisd")
AND subsystem == "org.yudi.m2v" AND category == "gpu-recovery"
AND eventMessage BEGINSWITH "event=local_submit_validation_lost ")'
probe="YUDI_GPU_RELAY_PROBE_$id"
predicate="$predicate OR (process == \"logger\" AND (eventMessage == \"$probe\" OR eventMessage == \"$probe.DONE\"))"
printf 'YUDI_GUEST_LIVE %s anchor guest_epoch_s=%s guest_tz=%s\n' "$id" "$(/bin/date +%s)" "$(/bin/date +%z)"
/usr/bin/log stream --style compact --level info --predicate "$predicate" >"$tmp/stream" 2>/dev/console &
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
    if ($0 ~ /[[:space:]]logger\[/ && length(probe) &&
        substr($0,length($0)-length(probe)-4) == (probe ".DONE")) exit
    if ($0 ~ /[[:space:]]logger\[/ && substr($0,length($0)-length(probe)+1) == probe) {
        stream_ready("logger_probe")
        next
    }
    process = ""
    for (i = 3; i <= 5 && i <= NF; i++) {
        if ($i ~ /^(WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd|Dock|WindowManager|CursorUIViewService|loginwindow|Finder)\[[[:xdigit:]]+:[[:xdigit:]]+\]$/)
            process = $i
    }
    if (process == "") next
    event = ""
    detail = ""
    if (process ~ /^Finder\[/) {
        if ($0 !~ /\[com[.]apple[.]SkyLight:default\] SLSTransaction decode timed out error [0-9]+$/ || length($NF)>10) next
        event = "sl_decode_timeout"
        detail = " error=" $NF
    } else if (process ~ /^WindowServer\[/ && $0 ~ /\[com[.]apple[.]SkyLight:default\] transaction [0-9]+ timed out$/) {
        if (length($(NF-2))>20) next
        event = "sl_transaction_timeout"
        detail = " transaction=" $(NF-2)
    } else if (process ~ /^loginwindow\[/) {
        if ($0 !~ /\[com[.]apple[.]loginUI:Windows\] -\[LUI2MultiWindowController prepareWindowsWithCompletion:\](_block_invoke(_[0-9]+)?)?(:[0-9]+)?: timed out$/) next
        event = "lock_prepare_timeout"
    } else if (process ~ /^(Dock|WindowManager|CursorUIViewService)\[/) {
        if (!match($0, /\[com[.]apple[.]coreanimation:Render\] fence tx observer [[:xdigit:]]+ timed out after [0-9]+[.][0-9]+$/)) next
        if (length($(NF-4)) > 16 || length($NF) > 16 || $NF + 0 <= 0) next
        event = "ca_observer_timeout"
        detail = " observer=" $(NF-4) " seconds=" $NF
    } else if (process !~ /^mediaanalysisd\[/ && match($0, /YUDI_COMMAND_UPLOAD bytes=[0-9]+ calls=[0-9]+ unmerged=[0-9]+( joined=[0-9]+)?$/)) {
        event = "command_upload"
        detail = " " substr($0, RSTART, RLENGTH)
    } else if (match($0, /YUDI_BOMAP [a-z][a-z-]* device=[^[:space:]]+ size=[0-9]+ status=0x[[:xdigit:]]+ cached=[0-9]+ evicted=[0-9]+ reclaimed=[0-9]+$/)) {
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
    } else if (process ~ /^WindowServer\[/ && match($0, /YUDI_WINDOW_ROOT count=[0-9]+ sid=[0-9]+ seed=[0-9]+ bytes=[0-9]+$/)) {
        event = "window_root"
        detail = " " substr($0,RSTART,RLENGTH)
    } else if (process ~ /^WindowServer\[/ && match($0, /YUDI_WINDOW_SAMPLE count=[0-9]+ sid=[0-9]+ seed=[0-9]+ bytes=[0-9]+$/)) {
        event = "window_sample"
        detail = " " substr($0,RSTART,RLENGTH)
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
    } else if (event == "command_upload" || event == "scanout_write" || event == "window_root" || event == "window_sample" || event == "surface_handoff" || event == "bomap" || event == "pressure_trim") {
        wall_second = $1 "T" substr($2, 1, 8)
        bucket = event == "bomap" && process ~ /^mediaanalysisd\[/ ? "media_bomap" : event
        if (wall_second != last_second[bucket]) { last_second[bucket] = wall_second; this_second[bucket] = 0 }
        if (this_second[bucket]++ >= 12) { dropped[bucket]++; next }
    } else if (event ~ /^(ib_lineage|ib_edge|cs_access|command_published|pipeline_companion|grow_witness|pipeline_witness|bomap_witness|local_submit_validation_lost)$/) {
        if (count[event]++ >= 16) { dropped[event]++; next }
    } else if (event ~ /^(sl_decode_timeout|sl_transaction_timeout|lock_prepare_timeout|ca_observer_timeout|ca_fence_timeout|render_array|render_array_error|render_target|submit_loss|render_rejected|render_abandoned|composition_native_error)$/) {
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
# A completed run can terminate the consumer before the log producer.
# Reap only the producer this script started. The timer still bounds a
# lost completion marker or an interrupted Android session.
kill "$source_pid" 2>/dev/null || true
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

# Sending the full script at 250 ms per line can outlast the capture
# allowance. Build the short form from this exact relay, never a copied blob.
compact_command() {
    digest=$(guest_script | sha256sum | cut -d ' ' -f 1)
    case "$digest" in ''|*[!0-9a-f]*) die "Missing relay digest";; esac
    [ "${#digest}" = 64 ] || die "Invalid relay digest"
    printf 'p=/private/tmp/yudi-first-fault-log-%s.sh\nh=%s\n' "$id" "$digest"
    printf "%s\n" "/usr/bin/base64 -D <<'YUDI_DIAG_GZIP' | /usr/bin/gzip -dc > \"\$p\""
    guest_script | gzip -c | base64 | awk '
        {buf=buf $0; while(length(buf)>=96){print substr(buf,1,96); buf=substr(buf,97)}}
        END {if(length(buf)) print buf; if(!NR) exit 1}'
    printf '%s\n' YUDI_DIAG_GZIP
    cat <<'CHECK_RELAY'
if test "$(/usr/bin/shasum -a 256 "$p" | /usr/bin/cut -d' ' -f1)" = "$h"; then
echo DIAG_SHA_OK_$h
CHECK_RELAY
    printf '/bin/sh "$p" "%s" "%s" </dev/null >/dev/null 2>/dev/console &\n' "$id" "$1"
    printf '%s\n' 'else echo DIAG_SHA_FAIL_$h' 'fi'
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
    } else if (message ~ /^event guest_seq=[0-9]+ guest_wall=[-0-9]+T[:.0-9]+([+-][0-9][0-9][0-9][0-9]|Z)? guest_process=(WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd|Dock|WindowManager|CursorUIViewService|loginwindow|Finder)\[[[:xdigit:]]+:[[:xdigit:]]+\] guest_event=[a-z_]+( |$)/) {
        field_count = split(message, fields, " ")
        if (fields[4] ~ /^guest_process=mediaanalysisd\[/ && fields[5] !~ /^guest_event=(bomap|pressure_trim|submit_loss|ib_lineage|cs_access|command_published|pipeline_companion|grow_witness|pipeline_witness|bomap_witness|local_submit_validation_lost)$/) next
        if (fields[5]=="guest_event=window_root" &&
            (fields[4] !~ /^guest_process=WindowServer\[/ || field_count!=10 ||
             message !~ / YUDI_WINDOW_ROOT count=[1-9][0-9]* sid=[1-9][0-9]* seed=[0-9]+ bytes=[1-9][0-9]*$/)) next
        if (fields[5]=="guest_event=window_sample" &&
            (fields[4] !~ /^guest_process=WindowServer\[/ || field_count!=10 ||
             message !~ / YUDI_WINDOW_SAMPLE count=[1-9][0-9]* sid=[1-9][0-9]* seed=[0-9]+ bytes=[1-9][0-9]*$/)) next
        # Clients can expire before WindowServer, or without a server timeout.
        # Do not let unrelated client messages advance the stream sequence.
        client = fields[4] ~ /^guest_process=(Dock|WindowManager|CursorUIViewService)\[/
        observer = fields[5] == "guest_event=ca_observer_timeout"
        if (client != observer) next
        login = fields[4] ~ /^guest_process=loginwindow\[/
        prepare = fields[5] == "guest_event=lock_prepare_timeout"
        if (login != prepare || (prepare && field_count != 5)) next
        if (observer && (field_count != 7 || fields[6] !~ /^observer=[[:xdigit:]]+$/ ||
                         length(fields[6]) > 25 || fields[7] !~ /^seconds=[0-9]+[.][0-9]+$/ ||
                         length(fields[7]) > 24 || substr(fields[7],9)+0 <= 0)) next
        finder = fields[4] ~ /^guest_process=Finder\[/
        decode = fields[5] == "guest_event=sl_decode_timeout"
        tx = fields[5] == "guest_event=sl_transaction_timeout"
        if (finder != decode || (decode && (field_count != 6 ||
            fields[6] !~ /^error=[0-9]+$/ || length(fields[6]) > 16))) next
        if (tx && (fields[4] !~ /^guest_process=WindowServer\[/ || field_count != 6 ||
                   fields[6] !~ /^transaction=[0-9]+$/ || length(fields[6]) > 32)) next
        if (fields[5] == "guest_event=ca_fence_timeout" &&
            (fields[4] !~ /^guest_process=WindowServer\[/ || field_count != 6 ||
             fields[6] !~ /^fence=(0x)?[[:xdigit:]]+$/)) next
        seq = substr(fields[2], 11) + 0
        if (!anchored || seq <= previous || ended) next
        previous = seq
        # Compositor, SkyLight and lock preparation timeouts stay on the
        # timeline as notes. They must not consume the first fault latch.
        # Presentation stalls and host/GPU failures have independent guards.
        if (fields[4] ~ /^guest_process=WindowServer\[/ &&
            fields[5] == "guest_event=recovery_failed" && !fault++) action = "guest-fault"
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
compact-command)
    [ "$#" -eq 1 ] || die 'Expected compact-command RUN_ID SECONDS'
    duration "$1"
    compact_command "$1"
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
