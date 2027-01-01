#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Runs in recovery's foreground. Only the ramdisk entrypoint can own this session.
set -eu
umask 077
bin=/system/bin
r=/data/adb/yudi-native
native_bin=$(cd -P "$(dirname "$0")" && pwd)
work=/tmp/yudi-recovery-live
fw=/sys/module/firmware_class/parameters/path
tracing=/sys/kernel/tracing
native=$native_bin/yudi-native-display
# Keep just the last authenticated run. This is diagnostic, never an input
# to boot, module unloading, guest shutdown or release selection.
result_ready=0
first_error=
record() (
    [ "$result_ready" = 1 ] || exit 0
    dst=$r/.recovery-result
    [ ! -L "$dst" ] && { [ ! -e "$dst" ] ||
        { [ -f "$dst" ] && [ "$(stat -c '%u:%g:%a:%h' "$dst")" = 0:0:600:1 ]; }; } || exit 1
    tmp=$(mktemp "$r/.recovery-result.XXXXXX") || exit 1
    trap 'rm -f "$tmp"' EXIT
    printf 'format=YUDI_REC1\nlauncher_sha256=%s\nsession=%s-%s\nstep=%s\nstatus=%s\nreason=%s\n' \
        "$sha" "$boot" "$owner" "$step" "$1" "$2" > "$tmp" || exit 1
    [ "$(stat -c '%u:%g:%a:%h' "$tmp")" = 0:0:600:1 ] || exit 1
    fsync "$tmp" || exit 1
    mv -f "$tmp" "$dst" || exit 1
    trap - EXIT
    fsync "$r" || exit 1
)
publish() {
    record "$1" "$2" || echo "YUDI_RECOVERY_RESULT_UNAVAILABLE step=$step status=$1" >&2
}
fail_once() {
    if [ -z "$first_error" ]; then
        first_error=$1
        publish failed "$1"
    fi
}
error() { fail_once "$1"; printf 'YUDI_RECOVERY_FAILED step=%s reason=%s\n' "$step" "$1" >&2; exit "${2:-1}"; }
step=context
[ "$#" -eq 1 ] || error arguments
case "$1" in check|run) action=$1 ;; *) error arguments ;; esac
[ "$(id -u)" = 0 ] && [ "$(getprop ro.product.device)" = yudi ] &&
    [ "$(getprop init.svc.recovery)" = running ] &&
    [ "$(getprop twrp.user.0.decrypt)" = 1 ] || error recovery-or-decryption
case "$(getprop ro.boot.slot_suffix)" in _a|_b) ;; *) error slot ;; esac
[ ! -e "$work" ] && [ ! -L "$work" ] || error session-exists
[ "$(readlink -f "$r")" = "$r" ] && [ "$(stat -c '%u:%g:%a' "$r")" = 0:0:700 ] || error runtime
solo_switch=/data/adb/yudi-tools/solo
# BEGIN SESSION
# Fields after the name, which may hold anything: 1 state, 3 group, 4 session.
stat_field() { awk -v n="$2" '{sub(/^[0-9]+ [(].*[)] /,""); print $n}' "/proc/$1/stat" 2>/dev/null; }
solo_wanted() {
    case "$(head -c 4 "$solo_switch" 2>/dev/null)" in
        on) return 0 ;;
        '') grep -q '^kit=/data/adb/yudi-native$' "$bin/yudi-recovery.sh" 2>/dev/null ;;
        *) return 1 ;;
    esac
}
# OrangeFox can exec the controller in its own process group. Leave it
# before taking the locks. setsid does not fork when we are not the leader.
want_solo=0
if [ "$action" = run ] && solo_wanted; then
    want_solo=1
    pgid=$(stat_field $$ 3)
    if [ -n "$pgid" ] && [ "$pgid" != "$$" ]; then
        exec setsid sh "$0" "$@"
    fi
fi
# END SESSION
if [ "$action" = run ]; then
    # Also serialize with the installed ramdisk during migration.
    original=/data/adb/yudi-macos
    [ "$(readlink -f "$original")" = "$original" ] && [ ! -L "$original/.select.lock" ] || error runtime
    exec 7>"$original/.select.lock"
    flock -n 0 <&7 || error selection-busy
    [ ! -L "$r/.select.lock" ] || error selection-lock
    exec 8>"$r/.select.lock"
    flock -n 0 <&8 || error selection-busy
fi
[ ! -e "$r/.upgrade-pending" ] && [ ! -e "$r/.fox-next" ] || error pending-operation
for module in xnu yudi_gpu yudi_dma16 yudi_scanout; do
    [ ! -d "/sys/module/$module" ] || error "busy-$module"
done
step=hardware
command -v setsid >/dev/null && command -v pgrep >/dev/null || error session-tools
character() { for node in "$@"; do [ ! -c "$node" ] || return 0; done; return 1; }
character /dev/dri/card* || error drm
character /dev/input/event* || error input
[ -c /dev/kgsl-3d0 ] && [ -r /dev/kgsl-3d0 ] && [ -w /dev/kgsl-3d0 ] || error kgsl
[ -c /dev/dma_heap/system ] && [ -r /dev/dma_heap/system ] || error dma-heap
[ -x "$native" ] && [ -r "$native_bin/yudi-frames.sh" ] && [ -r "$native_bin/yudi-stop.sh" ] || error overlay
[ -r "$fw" ] && [ -w "$fw" ] || error firmware-path
[ -w /dev/kmsg ] || error kmsg
if [ ! -d "$tracing/instances" ]; then
    [ -d "$tracing" ] && grep -qw tracefs /proc/filesystems || error tracefs
fi
# Prove the selected, digest-bound wrapper can run the native profile.
# No mounts, UI commands, device writes or insmod in check mode.
step=selection
sh "$bin/yudi-launch.sh" --check "$r" || error selection
sha=$(sed -n 's/^launcher_sha256=//p' "$r/active.conf")
case "$sha" in ''|*[!0-9a-f]*) error digest ;; esac
[ "${#sha}" = 64 ] || error digest
[ "$sha" != "710b9aac16e6eaa88a93775f1b760ecde04a64bfab18d4614c76cfe77dbafc6f" ] || error known-failed-launcher
rev=kit-$(printf %.16s "$sha")
printf 'revision=%s\nlauncher_sha256=%s\n' "$rev" "$sha" | cmp -s - "$r/active.conf" || error revision
boot=$(cat /proc/sys/kernel/random/boot_id)
printf '%s\n' "$boot" | grep -Eq '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' &&
    [ "${#boot}" = 36 ] || error boot-id
cycle=/tmp/yudi-cover-cycle
keyboard_cycle=0
if [ "$action" = run ] && [ -e "$cycle/request" ]; then
    keyboard_cycle=1
elif [ "$action" = run ]; then
    owner=$$
    result_ready=1
    publish running none
fi
release=$r/releases/$rev
[ "$release/rec" = "$native_bin" ] || error wrong-release
[ "$(cat "$release/GRAPHICS")" = native ] || error graphics
if [ "$action" = run ] && [ -e /tmp/yudi-wifi/allow-once ]; then error switch-unbound; fi
report=$(sh "$release/start.sh" --check recovery) || error preflight
printf '%s\n' "$report"
for pattern in '^FKI_BUDGET ' '^YUDI_RECOVERY_READY=1$' '^YUDI_RELEASE_VERIFIED$'; do
    printf '%s\n' "$report" | grep -q "$pattern" || error unpaired
done
disk=$(cat "$release/WORK-DISK")
[ -f "$disk" ] && [ "$(readlink -f "$disk")" = "$disk" ] || error disk
sh "$bin/yudi-storage.sh" "$release" "$disk" || {
    case $? in
        2) error space 72 ;;
        3) error battery 73 ;;
        *) error storage 74 ;;
    esac
}
# Explicit, one-shot keyboard diagnostic after OrangeFox releases DRM.
# The desktop never gives its live display to the keyboard worker.
if [ "$keyboard_cycle" = 1 ]; then
    [ "$(readlink -f "$cycle")" = "$cycle" ] &&
        [ "$(stat -c '%u:%g:%a' "$cycle")" = 0:0:700 ] &&
        [ -f "$cycle/request" ] && [ ! -L "$cycle/request" ] &&
        [ "$(stat -c '%u:%g:%a:%h' "$cycle/request")" = 0:0:600:1 ] &&
        printf '%s\n' "$sha" | cmp -s - "$cycle/request" || error keyboard-request
    [ ! -e "$cycle/log" ] && [ ! -L "$cycle/log" ] || error keyboard-log
    rm "$cycle/request" || error keyboard-consume
    exec sh "$native_bin/yudi-keyboard.sh" cycle >"$cycle/log" 2>&1
fi
if [ "$action" = check ]; then echo YUDI_RECOVERY_CHECKED; exit 0; fi

step=prepare
publish running none
socket=$work/display.sock
display=
monitor=
mounted=0
launched=0
halted=0
previous=$(cat "$fw")
tag=zero-diag-recovery-$boot-$$
base=$disk.yudi/visible-ab/$tag
. "$native_bin/yudi-frames.sh"

# Solo: OrangeFox ends once macOS is on the panel, and its memory goes back to
# Linux. Init ends a service with everything in its control group, so this
# session leaves that group before it starts anything. "on" or "off" in this
# file. Without it, on where the recovery offers macOS by itself.
solo=0
retired=0
guard=
stopped=
# BEGIN SOLO
fox_pid() {
    candidates=$(pidof recovery) || return 1
    case "$candidates" in ''|*[!0-9\ ]*) return 1 ;; esac
    set -- $candidates
    if [ "$#" -gt 1 ]; then
        # OrangeFox may keep a child named recovery in its own process group.
        # Only accept the leader reported by init, with no unrelated matches.
        fox=$(getprop init.svc_debug_pid.recovery) || return 1
        case "$fox" in ''|*[!0-9]*) return 1 ;; esac
        case " $candidates " in *" $fox "*) ;; *) return 1 ;; esac
        for candidate do
            [ "$(stat_field "$candidate" 3)" = "$fox" ] || return 1
        done
    else
        fox=$candidates
    fi
    case "$fox" in ''|*[!0-9]*) return 1 ;; esac
    [ "$fox" -gt 1 ]
}
# Where init put a process. The root of a hierarchy is nobody's.
groups() { grep -v ':/$' "/proc/$1/cgroup" 2>/dev/null; }
solo_detach() {
    while IFS=: read -r id names path; do
        [ "$path" != / ] || continue
        mnt=$(awk -v id="$id" -v names="$names" '
            id==0 && names=="" { if ($3=="cgroup2") {print $2; exit}; next }
            $3=="cgroup" {
                n=split($4,o,","); m=split(names,w,","); ok=0
                for (i=1;i<=m;i++) for (j=1;j<=n;j++) if (w[i]==o[j]) ok++
                if (ok==m) {print $2; exit}
            }' /proc/mounts)
        [ -n "$mnt" ] && echo "$1" > "$mnt/cgroup.procs" || return 1
    done < "/proc/$1/cgroup"
    [ -d "/proc/$1" ] && [ -z "$(groups "$1")" ]
}
# A previous desktop can leave its wireless helpers running under init, still
# in the recovery cgroup. Preserve only known standalone daemon sessions.
solo_radio() {
    [ -f "$1" ] && [ ! -L "$1" ] || return 0
    service_pid=$(cat "$1") || return 1
    case "$service_pid" in ''|*[!0-9]*) return 1 ;; esac
    proc=/proc/$service_pid
    [ -d "$proc" ] || return 0
    [ "$(stat_field "$service_pid" 2)" = 1 ] &&
        [ "$(stat_field "$service_pid" 3)" = "$service_pid" ] &&
        [ "$(stat_field "$service_pid" 4)" = "$service_pid" ] &&
        [ "$(readlink -f "$proc/exe")" = "$(readlink -f "$2")" ] &&
        tr '\000' '\n' < "$proc/cmdline" | grep -Fxq "$3" || return 1
    # Don't move helpers that init started outside the recovery cgroup.
    [ -n "$fox_groups" ] && [ "$(groups "$service_pid")" = "$fox_groups" ] || return 0
    solo_detach "$service_pid" || return 1
    echo "YUDI_SOLO_RADIO pid=$service_pid"
}
solo_leave() {
    fox_pid || return 1
    [ "$(stat_field $$ 3)" != "$(stat_field "$fox" 3)" ] || return 1
    solo_detach $$ || return 1
    fox_groups=$(groups "$fox" || :)
    # A stale or mismatched pidfile never permits a move. solo_clear performs
    # the final check and keeps the menu if a live helper was left behind.
    solo_radio /tmp/yudi-wifi/wpa.pid /tmp/yudi-wifi/run/ld-linux-aarch64.so.1 /tmp/yudi-wifi/run/wpa_supplicant || :
    solo_radio /tmp/yudi-bt/radio.pid /tmp/yudi-bt/yudi-bt /tmp/yudi-bt/yudi-bt || :
    for svc in dbus bluetoothd; do
        prog=$svc
        [ "$svc" != dbus ] || prog=dbus-daemon
        solo_radio "/tmp/yudi-bt/$svc.pid" /data/adb/yudi-bt/run/ld-linux-aarch64.so.1 "/data/adb/yudi-bt/run/$prog" || :
    done
    return 0
}
# One group in common is enough: init goes by a single hierarchy.
with_fox() {
    [ "$(stat_field "$1" 3)" != "$fox_group" ] || return 0
    groups "$1" | {
        while IFS= read -r line; do
            case "$where" in *"|$line|"*) exit 0 ;; esac
        done
        exit 1
    }
}
# Nothing of this session may still be where init would end it.
solo_clear() {
    fox_pid || return 1
    where="|$(groups "$fox" | tr '\n' '|')"
    fox_group=$(stat_field "$fox" 3)
    mine=$(stat_field $$ 4)
    for p in /proc/[0-9]*; do
        p=${p#/proc/}
        [ "$p" != "$fox" ] || continue
        if with_fox "$p"; then
            # A child of OrangeFox, such as file transfer, ends with it.
            if [ "$(stat_field "$p" 4)" = "$mine" ] ||
               tr '\000' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -Fq -e "$r/" -e /tmp/yudi-; then
                echo "YUDI_SOLO_HELD pid=$p"
                return 1
            fi
        fi
    done
}
# Only needed to unlock the data, which stays unlocked. qseecomd stays too, the
# secure side calls it at other times.
unlockers='vendor.keymint-qti vendor.keymaster-4-1 gatekeeper-1-0'
solo_services() {
    for s in $unlockers; do
        case "$1:$(getprop "init.svc.$s")" in
            stop:running) setprop ctl.stop "$s"; stopped="$stopped $s" ;;
            start:stopped) case " $stopped " in *" $s "*) setprop ctl.start "$s" ;; esac ;;
        esac
    done
}
# The recovery unpacks its files into memory. Its drivers are loaded by now, and
# come back with the next start of the tablet: 54 MiB.
solo_trim() {
    awk '$2=="/" && $3~/^(rootfs|ramfs|tmpfs)$/ {found=1} END {exit !found}' /proc/mounts || return 0
    [ -d "$1" ] && [ ! -L "$1" ] || return 0
    rm -f "$1"/*.ko && echo YUDI_SOLO_TRIMMED
}
available() { awk '$1=="MemAvailable:"{print $2}' /proc/meminfo; }
# The MTP FunctionFS endpoint belongs to recovery. Its disappearance
# unbinds the whole composite gadget, including the independent adbd.
# Only restore an already active yudi MTP+ADB link. Never enable debugging
# on a different USB profile or change a host-mode port.
solo_mtp_adb() {
    [ "$(getprop sys.usb.configfs)" = 1 ] &&
        [ "$(getprop sys.usb.config)" = mtp,adb ] &&
        [ "$(getprop sys.usb.state)" = mtp,adb ] &&
        [ "$(getprop init.svc.adbd)" = running ] &&
        [ "$(getprop sys.usb.ffs.ready)" = 1 ] &&
        [ "$(getprop sys.usb.controller)" = a600000.dwc3 ] &&
        [ "$(cat /sys/class/usb_role/a600000.ssusb-role-switch/role 2>/dev/null)" = device ]
}
solo_rebind_adb() {
    [ "$(getprop sys.usb.config)" = mtp,adb ] &&
        [ "$(cat /sys/class/usb_role/a600000.ssusb-role-switch/role 2>/dev/null)" = device ] || return 0
    # Follow Disable_MTP and let init tear down both FunctionFS links.
    # Re-enter adb even if the 'none' acknowledgement is delayed.
    setprop sys.usb.ffs.mtp.ready 0 || return 1
    setprop sys.usb.config none || return 1
    for tick in $(seq 1 30); do
        [ "$(getprop sys.usb.state)" = none ] && [ "$(getprop sys.usb.ffs.ready)" = 0 ] && break
        sleep .1
    done
    [ "$(getprop sys.usb.config)" = none ] || return 1
    setprop sys.usb.config adb || return 1
    for tick in $(seq 1 60); do
        if [ "$(getprop sys.usb.state)" = adb ] && [ "$(getprop sys.usb.ffs.ready)" = 1 ] &&
           [ "$(cat /config/usb_gadget/g1/UDC 2>/dev/null)" = a600000.dwc3 ]; then
            echo YUDI_SOLO_ADB_BOUND
            return 0
        fi
        sleep .1
    done
    return 1
}
solo_retire() {
    solo_clear || return 1
    restore_adb=0
    if solo_mtp_adb; then restore_adb=1; fi
    before=$(available)
    # The pipe to OrangeFox ends as well.
    trap '' PIPE
    exec > "$base.solo.log" 2>&1
    # Should this script be lost, somebody has to bring the menu back.
    setsid sh -c 'while kill -0 "$1" 2>/dev/null; do sleep 5; done; for s in $2; do [ "$(getprop "init.svc.$s")" != stopped ] || setprop ctl.start "$s"; done; setprop ctl.start recovery' guard $$ "$unlockers" < /dev/null > /dev/null 2>&1 &
    guard=$!
    setprop ctl.stop recovery
    for n in $(seq 1 100); do
        if [ ! -d "/proc/$fox" ] && [ "$(getprop init.svc.recovery)" != running ]; then
            retired=1
            solo_services stop
            solo_trim /lib/modules
            sleep 1
            echo "YUDI_SOLO_READY before_kb=$before after_kb=$(available)"
            if [ "$restore_adb" = 1 ]; then
                solo_rebind_adb || echo YUDI_SOLO_ADB_UNCONFIRMED
            fi
            return 0
        fi
        sleep .1
    done
    echo YUDI_SOLO_STILL_RUNNING
    return 1
}
solo_finish() {
    [ -z "$guard" ] || kill "$guard" 2>/dev/null || :
    [ "$retired" = 1 ] || return 0
    sync
    if [ "$1" = 0 ]; then
        echo YUDI_SOLO_REBOOT
        reboot
    else
        # The screen, the logs and the way to a second try.
        echo YUDI_SOLO_MENU
        solo_services start
        setprop ctl.start recovery
    fi
}
# END SOLO

# Never unload a guest merely because its UI or a worker disappeared. Wait
# for a positive halt bound to this boot, or explicit operator recovery.
guest_alive() {
    [ -d /sys/module/xnu ] || worker insmod modules/xnu.ko 2>/dev/null
}
stop_worker() {
    worker "$1" "$2" 2>/dev/null || return 0
    case "$1" in
        kernel|watch|pool)
            # A timeout may be in its own process group. Restrict termination
            # to the dedicated session of the verified worker, never the GUI.
            if [ "$pid" -gt 1 ] && member "$pid"; then
                for child in $(pgrep -s "$pid" '.*' 2>/dev/null); do
                    [ "$child" != "$pid" ] && member "$child" || continue
                    kill -TERM "$child" 2>/dev/null || :
                done
            fi ;;
    esac
    worker "$1" "$2" 2>/dev/null && kill -TERM "$pid" 2>/dev/null || :
}
member() {
    awk -v owner="$pid" '{sub(/^[0-9]+ [(].*[)] /,""); if ($4==owner) ok=1}
        END {exit !ok}' "/proc/$1/stat" 2>/dev/null
}
halt_receipt() {
    [ "$(cat "$base.boot-id" 2>/dev/null)" = "$boot" ] &&
        ! worker insmod modules/xnu.ko 2>/dev/null &&
        awk -v marker="YUDI_STARTUP_CAPTURE_READY $tag" '
            index($0, marker) { armed=1 }
            armed && /xnu: guest halted, run ended/ {found=1}
            END {exit !found}' "$base.kernel.log"
}
cleanup() {
    rc=$?
    trap - EXIT
    trap '' HUP INT TERM
    set +e
    if [ "$rc" != 0 ]; then fail_once unexpected; fi
    step=cleanup
    if [ -z "$first_error" ]; then publish running none; fi
    if [ -n "$monitor" ]; then
        kill -TERM "$monitor" 2>/dev/null
        wait "$monitor" 2>/dev/null
    fi
    if [ "$launched" = 1 ]; then
        while [ "$halted" = 0 ] && guest_alive; do
            if halt_receipt; then halted=1; break; fi
            echo YUDI_RECOVERY_WAIT_HALT
            sleep 3
        done
        stop_worker bridge bin/display-bridge
        stop_worker host bin/yudi-gpu
        stop_worker watch watch-iosurface-import.sh
        stop_worker pool pool-watch.sh
        stop_worker kernel capture-startup-kernel.sh
    fi
    if [ -n "$display" ]; then
        kill -TERM "$display" 2>/dev/null
        wait "$display" 2>/dev/null
    fi
    if [ "$launched" = 1 ]; then
        for module in xnu yudi_gpu yudi_scanout yudi_dma16; do
            [ -d "/sys/module/$module" ] || continue
            if [ "$module" = xnu ] && [ "$halted" != 1 ]; then rc=1; break; fi
            for n in $(seq 1 15); do
                [ "$(cat "/sys/module/$module/refcnt")" = 0 ] && break
                sleep 1
            done
            if [ "$(cat "/sys/module/$module/refcnt")" != 0 ] || ! rmmod "$module"; then
                echo "YUDI_RECOVERY_MODULE_BUSY $module"; rc=1; break
            fi
        done
        if [ ! -d /sys/module/xnu ] && [ "$(cat "$fw")" = "$release/firmware" ]; then
            printf '%s\n' "$previous" > "$fw" || rc=1
        fi
        if [ -f "$tracing/instances/$tag/tracing_on" ]; then
            echo 0 > "$tracing/instances/$tag/tracing_on"
            rmdir "$tracing/instances/$tag" || rc=1
        fi
    fi
    if [ "$mounted" = 1 ]; then umount "$tracing" || rc=1; fi
    rm -f "$socket" "$work/stop" "$work/native.pid"
    rmdir "$work" || rc=1
    if [ "$rc" = 0 ] && [ -z "$first_error" ] && [ "$halted" = 1 ] && [ "${verified:-0}" = 1 ]; then
        step=return
        publish returned none
    else
        rc=1
        fail_once cleanup
    fi
    printf 'YUDI_RECOVERY_RETURN status=%s\n' "$rc"
    solo_finish "$rc"
    exit "$rc"
}
mkdir -m 700 "$work" || error ownership
trap cleanup EXIT
trap 'error interrupted' HUP INT TERM
if [ ! -d "$tracing/instances" ]; then
    mount -t tracefs tracefs "$tracing" || error tracing
    mounted=1
fi
[ -w "$tracing/instances" ] || error trace-instances
state=$disk.yudi
if [ ! -e "$state" ]; then mkdir -m 700 "$state"; fi
[ "$(readlink -f "$state")" = "$state" ] && [ "$(stat -c '%u:%g:%a' "$state")" = 0:0:700 ] || error state
logs=$state/visible-ab
if [ ! -e "$logs" ]; then mkdir -m 700 "$logs"; fi
[ "$(readlink -f "$logs")" = "$logs" ] && [ -d "$logs" ] || error logs
[ ! -e "$base.launcher.status" ] && [ ! -e "$base.native.log" ] || error collision
if [ "$want_solo" = 1 ]; then
    if solo_leave; then solo=1; echo YUDI_SOLO_ARMED; else echo YUDI_SOLO_UNAVAILABLE; fi
fi
step=native
publish running none
"$native" "$socket" > "$base.native.log" 2>&1 7>&- 8>&- &
display=$!
echo "$display" > "$work/native.pid"
for n in $(seq 1 100); do
    kill -0 "$display" 2>/dev/null || error native-exited
    if [ -S "$socket" ] && grep -q '^YUDI_NATIVE_READY' "$base.native.log"; then break; fi
    sleep .1
done
[ -S "$socket" ] && grep -q '^YUDI_NATIVE_READY' "$base.native.log" || error native-timeout
step=launch
publish running none
printf 'YUDI_RECOVERY_SESSION=%s\n' "$tag"
launched=1
# Keep the session owner alive even when launch returns before the first frame.
status=0
sh "$release/start.sh" "$tag" recovery 7>&- 8>&- || status=$?
exec 7>&- 8>&-
if [ "$status" = 0 ]; then
    ( verify_frames ) > "$base.shared.log" 2>&1 &
    monitor=$!
elif ! guest_alive; then
    error launcher
else
    fail_once launcher
fi
# Both clocks use CLOCK_BOOTTIME. A KMS acknowledgement must be newer
# than the bridge's matching fenced handoff. An earlier clear is not enough.
# Comparing decimal strings also works beyond awk's exact integer range.
presented_after_share() {
    sent=$(awk -v tag="$tag" '
        $1=="YUDI_SHARED_FRAME" && $2=="session=" tag &&
        $3~/^serial=[1-9][0-9]*$/ && $4~/^boottime_ns=[1-9][0-9]*$/ {
            print substr($4,13); exit
        }' "$base.shared.log")
    [ -n "$sent" ] || return 1
    done_ns=$(tail -n 8 "$base.native.log" | awk -v t="$sent" '
        $1=="YUDI_NATIVE_FLIP" && $2~/^serial=[1-9][0-9]*$/ &&
        $3~/^slot=[01]$/ && $4~/^done_ns=[1-9][0-9]*$/ && $5~/^fenced=[01]$/ {
            d=substr($4,9)
            if (length(d)>length(t) || (length(d)==length(t) && ("x" d)>("x" t))) {
                print d; exit
            }
        }')
    [ -n "$done_ns" ] && live && kill -0 "$display" 2>/dev/null
}
step=monitor
if [ -z "$first_error" ]; then publish running none; fi
verified=0
asked=0
lost=0
while guest_alive; do
    if [ "$verified" = 1 ] && [ "$asked" = 0 ] && [ ! -e "$work/stop" ] && ! live; then
        if ! halt_receipt; then fail_once native-worker; fi
    fi
    if halt_receipt; then halted=1; break; fi
    # Display loss must not start disk teardown. A local stop receipt still
    # works after evdev and the socket have gone away.
    if [ "$lost" = 0 ] && ! kill -0 "$display" 2>/dev/null; then
        fail_once display-lost
        echo "YUDI_RECOVERY_LOST_DISPLAY session=$tag"
        lost=1
        status=1
    fi
    if [ "$lost" = 0 ] && [ "$verified" = 0 ] && [ -s "$base.shared.log" ] &&
       presented_after_share; then
        verified=1
        if [ -z "$first_error" ]; then publish presented none; fi
        echo "YUDI_RECOVERY_PRESENTED session=$tag boottime_ns=$sent done_ns=$done_ns"
    fi
    # Only a desktop that is seen to work is left alone with the tablet.
    if [ "$solo" = 1 ] && [ "$verified" = 1 ] && [ -z "$first_error" ] && [ "$asked" = 0 ]; then
        solo=0
        solo_retire || echo YUDI_SOLO_KEPT_MENU
    fi
    if [ "$asked" = 0 ] && { [ -f "$work/stop" ] ||
         grep -q '^YUDI_NATIVE_STOP_REQUEST' "$base.native.log"; }; then
        asked=1
        if [ -z "$first_error" ]; then
            if [ -f "$work/stop" ]; then step=stop; else step=gesture; fi
            publish running none
            step=monitor
        fi
        if sh "$native_bin/yudi-stop.sh" "$release" "$disk" "$tag"; then
            halted=1
            break
        fi
        fail_once halt-unconfirmed
        echo YUDI_RECOVERY_HALT_UNCONFIRMED
        status=1
    fi
    sleep 1
done
[ "$verified" = 1 ] && [ "$halted" = 1 ] && [ "$status" = 0 ] || error incomplete-session
