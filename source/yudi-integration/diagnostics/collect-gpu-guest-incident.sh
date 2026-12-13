#!/system/bin/sh
# SPDX-License-Identifier: MIT
set -eu

# Run alongside the Android collector after arming it.
# await RUN_ID WAIT_SECONDS waits for incident or the normal finish marker.
# window RUN_ID START_UTC END_UTC queries one known frame window, even after collection stops.
# console-send RUN_ID sends stdin as one serialized guest console program.
# guest-command, guest-window-command, and extract also work offline.
die() { printf '%s\n' "$*" >&2; exit 1; }
identifier() {
    case "$1" in ''|-*|*[!a-zA-Z0-9_-]*) die "Invalid identifier: $1";; esac
    [ "${#1}" -le 48 ] || die 'Identifier too long'
}

[ "$#" -ge 2 ] ||
    die "Usage: $0 await|guest-command|extract RUN_ID ARG, or window RUN_ID START_UTC END_UTC"
mode=$1
id=$2
identifier "$id"
shift 2

send_console() {
    root=/data/local/tmp/xnu-native-e2e-test
    [ -w "$root/console" ] || die 'Guest console is unavailable'
    # Keep one shared lock for the entire here-document, including its launch.
    # flock releases it on exit, even if a sender is killed. Never unlink it.
    exec 9> "$root/.guest-console.lock"
    # Android mksh closes persistent high FDs across exec. Pass the same open
    # description through stdin for flock while retaining FD 9 in this shell.
    flock -x 0 <&9 || die 'Cannot lock guest console'
    incomplete=$root/.guest-console-incomplete
    generation="$(cat /proc/sys/kernel/random/boot_id):$(stat -c '%i:%Y' /sys/module/xnu 2>/dev/null || printf absent)"
    if [ -r "$incomplete" ]; then
        grep -qx "generation=$generation" "$incomplete" &&
            die "Previous guest console program was interrupted in this guest. Evidence: $incomplete"
        # A reloaded XNU module owns a fresh console parser. Keep the old receipt.
        mv "$incomplete" "$incomplete.previous-$(date +%s)-$$"
    fi
    printf 'generation=%s\nrun=%s pid=%s\n' "$generation" "$id" "$$" > "$incomplete"
    while IFS= read -r line || [ -n "$line" ]; do
        printf '%s\n' "$line" >> "$root/console"
        sleep .25
    done
    rm "$incomplete"
    exec 9>&-
}

window_bounds() {
    [ "$#" -eq 2 ] || die 'Expected start and end in YYYY-MM-DDTHH:MM:SSZ'
    case "$1$2" in *[!0-9TZ:-]*) die 'Invalid UTC bounds';; esac
    LC_ALL=C awk -v start="$1" -v end="$2" '
    BEGIN {
        utc = "^[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]T[0-9][0-9]:[0-9][0-9]:[0-9][0-9]Z$"
        exit !(start ~ utc && end ~ utc && start < end)
    }' || die 'Expected increasing UTC bounds in YYYY-MM-DDTHH:MM:SSZ'
}

guest_command() {
    guest=/private/tmp/yudi-gpu-incident-$1.sh
    printf "cat > '%s' <<'YUDI_GPU_INCIDENT_EOF'\n" "$guest"
    cat <<'YUDI_GPU_INCIDENT_EOF'
#!/bin/sh
set -eu
exec >/dev/console
id=$1
attempt=$2
tmp=$(/usr/bin/mktemp -d /private/tmp/yudi-gpu-incident.XXXXXXXX)
query=
timer=
cleanup() {
    [ -z "$query" ] || kill "$query" 2>/dev/null || true
    [ -z "$timer" ] || kill "$timer" 2>/dev/null || true
    rm -f "$tmp/messages" "$0"
    rmdir "$tmp"
}
trap cleanup EXIT
trap '' HUP
trap 'exit 143' TERM
mark="YUDI_GUEST_INCIDENT $id $attempt"
printf '%s begin guest_query_utc=%s\n' "$mark" "$(/bin/date -u '+%Y-%m-%dT%H:%M:%SZ')"
predicate='(process != "mediaanalysisd" AND subsystem == "org.yudi.m2v" AND category == "gpu-recovery"
AND (eventMessage BEGINSWITH "event=device_lost" OR eventMessage BEGINSWITH "event=vulkan_device_loss_reason"
OR eventMessage BEGINSWITH "event=recovery_begin" OR eventMessage BEGINSWITH "event=recovery_failed"
OR eventMessage BEGINSWITH "event=recovery_succeeded"))
OR (process == "WindowServer" AND (eventMessage CONTAINS "AccessRevoked"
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
if [ "$#" -eq 4 ]; then
    start="${3%T*} ${3#*T}"
    end="${4%T*} ${4#*T}"
    set -- --start "${start%Z}" --end "${end%Z}"
    predicate='(process == "WindowServer" AND (
        eventMessage BEGINSWITH "YUDI_SCANOUT_WRITE "
        OR eventMessage BEGINSWITH "YUDI_DISPLAY_PLANE_WRITE "
        OR eventMessage BEGINSWITH "YUDI_COLOR_STORE "
        OR eventMessage BEGINSWITH "YUDI_DARWIN_IB_LINEAGE "
        OR eventMessage BEGINSWITH "YUDI_DARWIN_IB_EDGE "
        OR eventMessage BEGINSWITH "YUDI_COMP_"
        OR eventMessage BEGINSWITH "YUDI_HANDOFF_SURFACE "
        OR eventMessage BEGINSWITH "YUDI_RENDER_ABANDONED "
        OR eventMessage BEGINSWITH "YUDI_DARWIN_LOSS "
        OR eventMessage BEGINSWITH "event=render_rejected "))
        OR ((process == "Dock" OR process == "com.apple.dock.extra") AND (
            eventMessage BEGINSWITH "YUDI_COMP_"
            OR eventMessage BEGINSWITH "YUDI_IOSURFACE_SEEDED_BGRA "
            OR eventMessage BEGINSWITH "YUDI_DARWIN_LOSS "
            OR eventMessage BEGINSWITH "YUDI_BOMAP "
            OR eventMessage BEGINSWITH "XnuCpuMetal: newTextureIOSurface failed"
            OR eventMessage BEGINSWITH "XnuCpuMetal: syncToIOSurface failed"))
        OR ((process == "kernel" OR process == "WindowServer") AND eventMessage CONTAINS "YUDI_SCANOUT_READ ")'
else
    set -- --last 2m
fi
# Include the client side of the lock transition in both history modes.
# These are context records only. Keep the live first-fault trigger unchanged.
transition='(subsystem == "com.apple.coreanimation" AND (
    (process == "WindowServer" AND (eventMessage CONTAINS "timed out fence"
     OR eventMessage BEGINSWITH "failed to send rlfg reply"))
    OR ((process == "Dock" OR process == "WindowManager")
        AND eventMessage BEGINSWITH "fence tx observer" AND eventMessage CONTAINS "timed out")))
    OR (process == "WallpaperAgent" AND eventMessage BEGINSWITH "Presentation mode did change")'
predicate="($predicate) OR ($transition)"
TZ=UTC /usr/bin/log show "$@" --timezone UTC --style compact --info --predicate "$predicate" > "$tmp/messages" 2>/dev/null &
query=$!
( /bin/sleep 22; kill "$query" 2>/dev/null || true ) &
timer=$!
if wait "$query"; then result=0; else result=$?; fi
query=
/usr/bin/awk -v mark="$mark" '
/^[0-9][0-9][0-9][0-9]-/ {
    kind = "recovery"; limit = 40
    if (/YUDI_SCANOUT_WRITE /) { kind = "scanout"; limit = 64 }
    else if (/YUDI_SCANOUT_READ /) { kind = "scanout_read"; limit = 64 }
    else if (/YUDI_DISPLAY_PLANE_WRITE /) { kind = "plane_write"; limit = 64 }
    else if (/YUDI_IOSURFACE_SEEDED_BGRA /) { kind = "seeded_bgra"; limit = 64 }
    else if (/XnuCpuMetal: (newTextureIOSurface|syncToIOSurface) failed/) { kind = "surface_error"; limit = 64 }
    else if (/YUDI_COLOR_STORE /) { kind = "color_store"; limit = 64 }
    else if (match($0, /YUDI_COMP_[A-Z_]+ /)) {
        kind = substr($0, RSTART, RLENGTH - 1); limit = 96
    }
    else if (/YUDI_HANDOFF_SURFACE /) { kind = "surface"; limit = 24 }
    else if (/YUDI_DARWIN_CS_ACCESS /) {
        if ($0 !~ /[[:space:]](WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd)\[/ || !match($0, /YUDI_DARWIN_CS_ACCESS( [a-z][a-z0-9_]*=[-[:alnum:]_,.:+]+)+$/) || RLENGTH > 640) next
        kind = "cs_access"; limit = 16
    }
    else if (/YUDI_DARWIN_GROW_WITNESS /) {
        if ($0 !~ /[[:space:]](WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd)\[/ || !match($0, /YUDI_DARWIN_GROW_WITNESS( [a-z][a-z0-9_]*=[-[:alnum:]_,.:+]+)+$/) || RLENGTH > 640) next
        kind = "grow_witness"; limit = 16
    }
    else if (/YUDI_DARWIN_PIPELINE_WITNESS /) {
        if ($0 !~ /[[:space:]](WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd)\[/ || !match($0, /YUDI_DARWIN_PIPELINE_WITNESS( [a-z][a-z0-9_]*=[-[:alnum:]_,.:+]+)+$/) || RLENGTH > 640) next
        kind = "pipeline_witness"; limit = 16
    }
    else if (/YUDI_BOMAP witness-v1 /) {
        if ($0 !~ /[[:space:]](WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd)\[/ || !match($0, /YUDI_BOMAP witness-v1( [a-z][a-z0-9_]*=[-[:alnum:]_,.:+]+)+$/) || RLENGTH > 640) next
        kind = "bomap_witness"; limit = 16
    }
    else if (/YUDI_DARWIN_PIPELINE_COMPANION /) {
        if ($0 !~ /[[:space:]](WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd)\[/ || !match($0, /YUDI_DARWIN_PIPELINE_COMPANION raw_iova=0x[[:xdigit:]]+ raw_bytes=[0-9]+ command_iova=0x[[:xdigit:]]+ backing_bytes=[0-9]+ first_offset=[0-9]+ reserved_bytes=[0-9]+$/)) next
        kind = "pipeline_companion"; limit = 16
    }
    else if (/YUDI_DARWIN_COMMAND_PUBLISHED /) {
        if ($0 !~ /[[:space:]](WindowServer|com[.]apple[.]WebKit[.]GPU|mediaanalysisd)\[/ || !match($0, /YUDI_DARWIN_COMMAND_PUBLISHED role=(grow|empty-tes|pipeline) handle=0x[[:xdigit:]]+ iova=0x[[:xdigit:]]+ offset=[0-9]+ bytes=[0-9]+$/)) next
        kind = "command_published"; limit = 16
    }
    else if (/event=local_submit_validation_lost generation=[0-9]+ vk_queue=[0-9]+ serial=[0-9]+$/) { kind = "local_submit_validation_lost"; limit = 16 }
    else if (/YUDI_BOMAP /) { kind = /[[:space:]]mediaanalysisd\[/ ? "media_bomap" : "bomap"; limit = 64 }
    else if (/YUDI_PRESSURE_TRIM epoch=[0-9]+ source=(local|relay) cached=[0-9]+ cache_bytes=[0-9]+ retired=[0-9]+ retire_bytes=[0-9]+ pending=[0-9]+$/) { kind = "pressure_trim"; limit = 64 }
    else if (/YUDI_DARWIN_LOSS stage=[a-z-]+ dev=[^[:space:]]+ status=0x[[:xdigit:]]+( before=[0-9]+ observed=[0-9]+)?( ib_kind=[a-z0-9-]+ ib_root=[0-9]+ ib_level=[0-9]+ ib_packet=[01] ib_dword=[0-9]+ ib_header=0x[[:xdigit:]]+ ib_stream=0x[[:xdigit:]]+ ib_address=0x[[:xdigit:]]+ ib_bytes=[0-9]+)?$/) { kind = "submit_loss"; limit = 24 }
    else if (/YUDI_DARWIN_IB_LINEAGE /) {
        if ($0 !~ /[[:space:]](WindowServer|mediaanalysisd)\[[[:xdigit:]]+:[[:xdigit:]]+\][[:space:]]/ || !match($0, /YUDI_DARWIN_IB_LINEAGE v=1 dev=0x[[:xdigit:]]+ ib_root=[0-9]+ ib_level=[0-9]+( [a-z][a-z0-9_]*=[-[:alnum:]_,.]+)+$/) || RLENGTH > 640) next
        kind = "ib_lineage"; limit = 16
    }
    else if (/YUDI_DARWIN_IB_EDGE /) {
        if ($0 !~ /[[:space:]]WindowServer\[[[:xdigit:]]+:[[:xdigit:]]+\][[:space:]]/ || !match($0, /YUDI_DARWIN_IB_EDGE v=1 dev=0x[[:xdigit:]]+ ib_root=[0-9]+ ib_level=[0-9]+ ib_stream=0x[[:xdigit:]]+ bo_handle=0x[[:xdigit:]]+ parent_stream=0x[[:xdigit:]]+ parent_dword=[0-9]+ parent_header=0x[[:xdigit:]]+ parent_opcode=0x[[:xdigit:]]+$/) || RLENGTH > 640) next
        kind = "ib_edge"; limit = 16
    }
    else if (/event=render_rejected seq=[0-9]+ .*error=/) { kind = "render_rejected"; limit = 24 }
    else if (/YUDI_RENDER_ABANDONED cb=[^[:space:]]+ native_submit=0$/) { kind = "render_abandoned"; limit = 24 }
    else if (/YUDI_RENDER_ARRAY |XnuCpuMetal: set(Viewports|ScissorRects)/) { kind = "render_array"; limit = 16 }
    else if (/YUDI_RENDER_TARGET /) { kind = "render_target"; limit = 16 }
    else if (/timed out fence/) { kind = "fence"; limit = 24 }
    else if (/fence tx observer .*timed out/) { kind = "observer"; limit = 24 }
    else if (/failed to send rlfg reply/) { kind = "reply"; limit = 48 }
    else if (/Presentation mode did change/) { kind = "mode"; limit = 12 }
    else if (/YUDI_PRESSURE_TRIM /) { next }
    if (/[[:space:]]Dock\[/) kind = "dock_" kind
    else if (/[[:space:]]com[.]apple[.]dock[.]extra\[/) kind = "dock_extra_" kind
    limits[kind] = limit
    slot = count[kind]++ % limit
    if ((kind, slot) in rows) delete retained[rows[kind, slot]]
    retained[NR] = $0
    rows[kind, slot] = NR
}
END {
    for (i = 1; i <= NR; ++i)
        if (i in retained) printf "%s record %s\n", mark, retained[i]
    for (kind in count)
        if (count[kind] > limits[kind])
            printf "%s dropped kind=%s records=%d\n", mark, kind, count[kind] - limits[kind]
    fflush()
}' "$tmp/messages"
printf '%s end log_show_exit=%s\n' "$mark" "$result"
YUDI_GPU_INCIDENT_EOF
    printf '%s\n' YUDI_GPU_INCIDENT_EOF
    printf "/bin/sh '%s' '%s'" "$guest" "$id"
    for argument do printf " '%s'" "$argument"; done
    printf '%s\n' ' </dev/null >/dev/null 2>/dev/console &'
}

extract() {
    awk -v id="$id" -v attempt="$1" '
BEGIN { prefix = "fki: darwin console: YUDI_GUEST_INCIDENT " id " " attempt " " }
{
    at = index($0, prefix)
    if (!at || substr($0, 1, at - 1) !~ /^\[[[:space:]]*[0-9]+\.[0-9]+\][[:space:]]*$/) next
    clock = substr($0, 1, at - 1)
    gsub(/[][[:space:]]/, "", clock)
    text = substr($0, at + length(prefix))
    sub(/\r$/, "", text)
    if (text ~ /^begin guest_query_utc=[-0-9]+T[:0-9]+Z$/) {
        if (started++) next
    } else if (text ~ /^record [0-9][0-9][0-9][0-9]-/ ||
               text ~ /^dropped kind=[A-Za-z0-9_]+ records=[0-9]+$/ ||
               text ~ /^end log_show_exit=[0-9]+$/) {
        if (!started) next
    } else {
        next
    }
    printf "android_printk_uptime=%s %s\n", clock, text
    fflush()
    if (text ~ /^end /) { complete = 1; exit }
}
END { if (!complete) exit 1 }'
}

uptime_s() { cut -d . -f 1 /proc/uptime; }

await() {
    case "$1" in ''|0*|*[!0-9]*) die 'Expected positive wait seconds';; esac
    [ "${#1}" -le 4 ] && [ "$1" -le 3600 ] || die 'Wait limit must be between 1 and 3600 seconds'
    root=/data/local/tmp/xnu-native-e2e-test
    out=$root/first-fault/$id
    deadline=$(($(uptime_s) + $1))
    while [ ! -r "$out/incident" ]; do
        if [ -r "$out/finished" ] || [ "$(uptime_s)" -ge "$deadline" ]; then
            [ -r "$out/incident" ] || return 0
            break
        fi
        sleep 1
    done

    collect_history "$out/guest-incident-history.log"
}

collect_history() {
    output=$1
    shift
    [ ! -e "$output" ] || return 0
    [ -w "$root/console" ] || die 'Guest console is unavailable'
    lock=$out/.guest-history-collecting
    mkdir "$lock" || die 'Guest history collection is already running'
    trap 'rmdir "$lock" 2>/dev/null || true' EXIT
    [ ! -e "$output" ] || return 0
    attempt="$(date +%s)-$$"
    tmp=${output%.log}.$attempt.part
    if [ "$#" -eq 2 ]; then
        printf 'window_start_utc=%s window_end_utc=%s\n' "$1" "$2" > "$tmp"
    else
        printf 'incident=%s\n' "$(cat "$out/incident")" > "$tmp"
    fi
    guest_command "$attempt" "$@" | send_console
    if ! timeout 35 dmesg -w | extract "$attempt" >> "$tmp"; then
        printf 'capture_status=guest_reply_incomplete\n' >> "$tmp"
        die "Guest log reply incomplete. Partial evidence: $tmp"
    fi
    grep -Eq ' end log_show_exit=0$' "$tmp" ||
        die "Guest log query failed. Evidence: $tmp"
    mv "$tmp" "$output"
}

case "$mode" in
console-send)
    [ "$#" -eq 0 ] || die 'Expected console-send RUN_ID with the program on stdin'
    send_console
    ;;
await|guest-command|extract)
    [ "$#" -eq 1 ] || die 'Expected one argument after RUN_ID'
    case "$mode" in
    await) await "$1";;
    guest-command) identifier "$1"; guest_command "$1";;
    extract) identifier "$1"; extract "$1";;
    esac
    ;;
window)
    window_bounds "$@"
    root=/data/local/tmp/xnu-native-e2e-test
    out=$root/first-fault/$id
    [ -d "$out" ] || die 'Capture directory is missing'
    collect_history "$out/guest-frame-window-$1-$2.log" "$@"
    ;;
guest-window-command)
    [ "$#" -eq 3 ] || die 'Expected ATTEMPT START_UTC END_UTC'
    identifier "$1"
    window_bounds "$2" "$3"
    guest_command "$@"
    ;;
*) die "Unknown mode: $mode";;
esac
