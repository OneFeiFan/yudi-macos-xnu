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
fault_key=
identifier "$id"
shift 2

send_console() {
    root=/data/local/tmp/xnu-native-e2e-test
    # Keep one shared lock for the entire here-document, including its launch.
    # flock releases it on exit, even if a sender is killed. Never unlink it.
    exec 9> "$root/.guest-console.lock"
    # Android mksh closes persistent high FDs across exec. Pass the same open
    # description through stdin for flock while retaining FD 9 in this shell.
    flock -x 0 <&9 || die 'Cannot lock guest console'
    default_console="$root/console"
    console=${YUDI_GPU_DIAG_CONSOLE:-$default_console}
    [ -w "$console" ] && [ "$(cat /sys/module/xnu/parameters/console_in)" = "$console" ] ||
        die 'Guest console does not match the running session'
    incomplete=$root/.guest-console-incomplete
    generation="$(cat /proc/sys/kernel/random/boot_id):$(stat -c '%i:%Y' /sys/module/xnu 2>/dev/null || printf absent)"
    if [ -r "$incomplete" ]; then
        grep -qx "generation=$generation" "$incomplete" &&
            die "Previous guest console program was interrupted in this guest. Evidence: $incomplete"
        # A reloaded XNU module owns a fresh console parser. Keep the old receipt.
        mv "$incomplete" "$incomplete.previous-$(date +%s)-$$"
    fi
    printf 'generation=%s\nrun=%s pid=%s\n' "$generation" "$id" "$$" > "$incomplete"
    if [ "${YUDI_GPU_DIAG_REC:-0}" = 1 ]; then
        sh "$(dirname "$0")/send-rec-console.sh" "$console" "$id" || die 'REC console transfer failed'
    else
        while IFS= read -r line || [ -n "$line" ]; do
            printf '%s\n' "$line" >> "$console"
            sleep .25
        done
    fi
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

# Match the same guest publication, even if its relay arrived after the read.
# Pass only a decimal triple. Missing or ambiguous records keep ordinary history.
publication_key() {
    awk '
    $2=="guest-fault" && / guest_event=scanout_sample_changed / {
        for(i=3;i<=NF;i++){
            n=split($i,field,"=")
            if(field[1]=="sid" || field[1]=="seed" || field[1]=="published"){
                if(field[2]!~/^[0-9]+$/ || length(field[2])>20 || n!=2 || (field[1] in val))exit
                val[field[1]]=field[2]
            }
        }
        if(length(val["sid"]) && length(val["seed"]) && length(val["published"]))
            print val["sid"] ":" val["seed"] ":" val["published"]
        exit
    }' "$1"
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
OR eventMessage BEGINSWITH "YUDI_COMP_SCANOUT_REOPEN "
OR eventMessage BEGINSWITH "YUDI_COMP_SCANOUT_OPEN "
OR eventMessage BEGINSWITH "YUDI_COMP_SCANOUT_MERGE "
OR eventMessage BEGINSWITH "YUDI_COMP_SCANOUT_CLOSE "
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
# Keep typed Render observers from any client in post-incident history.
# The live relay separately limits which processes may stop a workload.
# History provides context for the first client or server timeout seen live.
transition='(subsystem == "com.apple.SkyLight" AND category == "default" AND (
    (process == "Finder" AND eventMessage BEGINSWITH "SLSTransaction decode timed out error ")
    OR (process == "WindowServer" AND eventMessage BEGINSWITH "transaction " AND eventMessage ENDSWITH " timed out")))
    OR (subsystem == "com.apple.coreanimation" AND (
    (process == "WindowServer" AND (eventMessage CONTAINS "timed out fence"
     OR eventMessage BEGINSWITH "failed to send rlfg reply"))
    OR (category == "Render"
        AND eventMessage BEGINSWITH "fence tx observer " AND eventMessage CONTAINS "timed out after ")))
    OR (process == "Dock" AND subsystem == "com.apple.wallpaper" AND (
        eventMessage == "Committing coordinated transition for kSLSCoordinatedScreenUnlockNotificationName"
        OR eventMessage == "Committing coordinated transition for kSLSCoordinatedScreenLockNotificationName"
        OR eventMessage == "Continuing coordinated transition for kSLSCoordinatedScreenLockNotificationName"
        OR eventMessage == "Continuing coordinated transition for kSLSCoordinatedScreenUnlockNotificationName"))
    OR (process == "loginwindow" AND (
        (subsystem == "com.apple.loginUI" AND category == "Windows"
         AND eventMessage BEGINSWITH "-[LUI2MultiWindowController prepareWindowsWithCompletion:]"
         AND eventMessage ENDSWITH "timed out")
        OR (subsystem == "com.apple.loginwindow.logging" AND category == "Standard" AND (
            eventMessage == "-[LWDefaultScreenLockUI _raiseLockUI] | activate loginwindow"
            OR eventMessage == "-[LWDefaultScreenLockUI _raiseLockUI] | setEnabled:YES"
            OR eventMessage == "-[LWDefaultScreenLockUI _raiseLockUI] | show windows"))))
    OR (process == "WallpaperAgent" AND eventMessage BEGINSWITH "Presentation mode did change")'
predicate="($predicate) OR ($transition)"
TZ=UTC /usr/bin/log show "$@" --timezone UTC --style compact --info --predicate "$predicate" > "$tmp/messages" 2>/dev/null &
query=$!
( /bin/sleep 22; kill "$query" 2>/dev/null || true ) &
timer=$!
if wait "$query"; then result=0; else result=$?; fi
query=
/usr/bin/awk -v focus="${YUDI_FOCUS_KEY:-}" -v mark="$mark" '
function second(t, a) {
    if (t !~ /^[0-9][0-9]:[0-9][0-9]:[0-9][0-9]/) return -1
    split(t, a, ":")
    return a[1]*3600+a[2]*60+int(a[3])
}
BEGIN {
    center = -1
    if (focus ~ /^[0-9]+:[0-9]+:[0-9]+$/) {
        split(focus, key, ":")
        needle = " YUDI_SCANOUT_WRITE sid=" key[1] " seed=" key[2] " t="
        file = ARGV[1]
        while ((getline line < file) > 0) {
            pos = index(line, needle)
            if (!pos || line !~ / WindowServer\[/ || line !~ / ok=1([[:space:]]|$)/) continue
            split(substr(line, pos+length(needle)), pair, /[\/ ]/)
            if (("t" pair[2]) != ("t" key[3])) continue
            split(line, words, /[[:space:]]+/)
            center = second(words[2])
            ++hits
        }
        close(file)
        if (hits != 1) center = -1
    }
}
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
    else if (/\[com[.]apple[.]SkyLight:/) {
        if (/[[:space:]]WindowServer\[.*\] \[com[.]apple[.]SkyLight:default\] transaction [0-9]+ timed out$/ && length($(NF-2)) <= 20) { kind = "sl_transaction"; limit = 16 }
        else if (/[[:space:]]Finder\[.*\] \[com[.]apple[.]SkyLight:default\] SLSTransaction decode timed out error [0-9]+$/ && length($NF) <= 10) { kind = "sl_decode"; limit = 16 }
        else next
    }
    else if (/timed out fence/) { kind = "fence"; limit = 24 }
    else if (/Committing coordinated transition for kSLSCoordinatedScreenUnlockNotificationName$/) { kind = "unlock"; limit = 12 }
    else if (/Committing coordinated transition for kSLSCoordinatedScreenLockNotificationName$/) { kind = "lock"; limit = 12 }
    else if (/Continuing coordinated transition for kSLSCoordinatedScreen(Unlock|Lock)NotificationName$/) { kind = "continuation"; limit = 24 }
    else if (/[[:space:]]loginwindow\[.*\] \[com[.]apple[.](loginUI:Windows|loginwindow[.]logging:Standard)\] /) {
        if (/-\[LUI2MultiWindowController prepareWindowsWithCompletion:\](_block_invoke(_[0-9]+)?)?(:[0-9]+)?: timed out$/) { kind = "prepare_timeout"; limit = 12 }
        else if (/-\[LWDefaultScreenLockUI _raiseLockUI\] [|] (activate loginwindow|setEnabled:YES|show windows)$/) { kind = "lock_ui"; limit = 36 }
        else next
    }
    else if (/fence tx observer /) {
        if (!match($0, /\[com[.]apple[.]coreanimation:Render\] fence tx observer [[:xdigit:]]+ timed out after [0-9]+[.][0-9]+$/)) next
        if (length($(NF-4)) > 16 || length($NF) > 16 || $NF + 0 <= 0) next
        kind = "observer"; limit = 24
    }
    else if (/failed to send rlfg reply/) { kind = "reply"; limit = 48 }
    else if (/Presentation mode did change/) { kind = "mode"; limit = 12 }
    else if (/YUDI_PRESSURE_TRIM /) { next }
    if (/[[:space:]]Dock\[/) kind = "dock_" kind
    else if (/[[:space:]]com[.]apple[.]dock[.]extra\[/) kind = "dock_extra_" kind
    # Both passes see the same two-minute log query. Account for midnight.
    if (center >= 0 && (kind=="scanout" || kind=="scanout_read" || kind ~ /^YUDI_COMP_SCANOUT_/)) {
        sec = second($2)
        gap = sec - center
        if (gap < 0) gap = -gap
        if (sec >= 0 && (gap <= 1 || gap >= 86399)) {
            kind = "first_" kind
            limit = 384
        }
    }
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
    if [ -n "${fault_key:-}" ]; then
        case "$fault_key" in *[!0-9:]*) die 'Invalid publication key';; esac
        printf "YUDI_FOCUS_KEY=%s " "$fault_key"
    fi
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

    # Stop only the workload explicitly bound to this collector and console.
    if [ "${YUDI_COMBO_RUN:-}" = "$id" ]; then
        case "$id" in
            combo-ring-?*)
                printf '/bin/sh /private/var/tmp/%s/stop-run </dev/null >/dev/console 2>&1 &\n' "$id" |
                    send_console || echo 'stop dispatch failed' >> "$out/stop-request.log"
                ;;
        esac
    fi
    collect_history "$out/guest-incident-history.log"
}

collect_history() {
    output=$1
    shift
    [ ! -e "$output" ] || return 0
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
    fault_key=
    if [ "$#" -eq 0 ] && [ -s "$out/guest-events.log" ]; then
        fault_key=$(publication_key "$out/guest-events.log") || fault_key=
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
    await)
        await "$1"
        # The joint launcher selected the console. Do not send anything
        # from standalone history queries or on a different guest.
        if [ -n "${YUDI_GPU_DIAG_CONSOLE:-}" ] && [ -r "$out/finished" ]; then
            printf '/usr/bin/logger -t yudi-gpu YUDI_GPU_RELAY_PROBE_%s.DONE\n' "$id" | send_console
        fi
        ;;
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
