#!/system/bin/sh
set -eu
# Android root. Arms both host and guest probes, without starting a workload.
# arm-gpu-diagnostics.sh RUN_ID SESSION_TAG GUEST_SECONDS
[ "$#" -eq 3 ] || { echo "Usage: $0 RUN_ID SESSION_TAG GUEST_SECONDS" >&2; exit 2; }
id=$1
session=$2
seconds=$3
case "$id" in ''|-*|*[!a-zA-Z0-9_-]*) exit 2;; esac
case "$session" in ''|-*|*[!a-zA-Z0-9_-]*) exit 2;; esac
case "$seconds" in ''|0*|*[!0-9]*) exit 2;; esac
[ "${#id}" -le 48 ] && [ "${#seconds}" -le 4 ] && [ "$seconds" -ge 10 ] && [ "$seconds" -le 3540 ] || exit 2

root=/data/local/tmp/xnu-native-e2e-test
dir=$(dirname "$0")
collector=$dir/capture-gpu-first-fault.sh
relay=$dir/forward-gpu-guest-log.sh
history=$dir/collect-gpu-guest-incident.sh
out=$root/first-fault/$id
launcher=$root/first-fault/$id.launcher
test -r "$collector" && test -r "$relay" && test -r "$history"
# Bind both guest programs to the selected session, including the background
# history query. An old work disk can leave a writable but inactive console.
default_console="$root/console"
export YUDI_GPU_DIAG_CONSOLE=${YUDI_GPU_DIAG_CONSOLE:-$default_console}
test -w "$YUDI_GPU_DIAG_CONSOLE" &&
    test "$(cat /sys/module/xnu/parameters/console_in)" = "$YUDI_GPU_DIAG_CONSOLE" ||
    { echo 'Guest console does not match the running session' >&2; exit 1; }
mkdir -p "$root/first-fault"
[ ! -e "$out" ] && mkdir "$launcher"

# The restricted recovery service only handles desktop status and shutdown.
# In manual mode run the identical guest-script from the logged-in session.
# No console commands (including post-incident history) may be sent in this mode.
manual=${YUDI_GPU_DIAG_MANUAL:-0}
case "$manual" in 0|1) ;; *) exit 2 ;; esac
armed=0
trap 'if [ "$armed" -eq 0 ] && [ -f "$out/ready" ]; then sh "$collector" stop "$id"; fi' EXIT
nohup sh "$collector" collect "$id" "$session" "$((seconds + 50))" > "$launcher/host.log" 2>&1 < /dev/null &
host=$!
for n in $(seq 1 40); do
    if [ -f "$out/ready" ]; then break; fi
    kill -0 "$host" 2>/dev/null || break
    sleep .25
done
[ -f "$out/ready" ] || { cat "$launcher/host.log" >&2; exit 1; }

nohup sh "$relay" follow "$id" "$((seconds + 30))" "$collector" > "$launcher/guest.log" 2>&1 < /dev/null &
guest_relay=$!
guest_public=${YUDI_GPU_DIAG_GUEST_DIR:-}
guest_base=${YUDI_GPU_DIAG_GUEST_BASE:-}
if [ "$manual" = 1 ]; then
    sh "$relay" guest-script "$id" "$seconds" > "$launcher/guest.sh"
    toybox sha256sum "$launcher/guest.sh"
    printf 'GPU_DIAGNOSTICS_WAIT_GUEST %s %s\n' "$id" "$seconds"
elif [ -z "$guest_public$guest_base" ]; then
    form=compact-command
    if [ "${YUDI_GPU_DIAG_REC:-0}" = 1 ]; then form=guest-command; fi
    sh "$relay" "$form" "$id" "$seconds" > "$launcher/guest.command"
else
    case "$guest_base" in
        http://192.168.77.1:[0-9]*) ;;
        *) echo "Invalid guest diagnostics delivery URL" >&2; exit 2 ;;
    esac
    case "$guest_base" in *[!a-zA-Z0-9.:/_-]*) exit 2;; esac
    [ -d "$guest_public" ] && [ -w "$guest_public" ]
    name="yudi-first-fault-log-$id.sh"
    private="/private/tmp/$name"
    payload="$guest_public/$name"
    sh "$relay" guest-script "$id" "$seconds" > "$payload"
    hash=$(toybox sha256sum "$payload" | cut -d ' ' -f 1)
    {
        printf 'p=%s\nh=%s\nu=%s/%s\n' "$private" "$hash" "$guest_base" "$name"
        printf '%s\n' '/usr/bin/curl --noproxy "*" -fSs --max-time 8 "$u" -o "$p"'
        printf 'printf "%%s  %%s\\n" "$h" "$p" | /usr/bin/shasum -c && /bin/sh "$p" "%s" "%s" </dev/null >/dev/null 2>/dev/console &\n' "$id" "$seconds"
    } > "$launcher/guest.command"
fi
if [ "$manual" = 0 ]; then
    sh "$history" console-send "$id" < "$launcher/guest.command"
fi

# Fresh guest processes can take more than ten seconds to publish their first events.
for n in $(seq 1 180); do
    [ ! -f "$out/finished" ] && kill -0 "$host" "$guest_relay" 2>/dev/null || break
    if grep -q ' end log_stream_exit=' "$out/guest-events.log" 2>/dev/null; then break; fi
    if grep -q ' anchor guest_epoch_s=' "$out/guest-events.log" 2>/dev/null &&
       grep -q ' stream_ready source=' "$out/guest-events.log" 2>/dev/null; then
        if [ "$manual" = 0 ]; then
            nohup sh "$history" await "$id" "$((seconds + 50))" > "$launcher/guest-history.log" 2>&1 < /dev/null &
        fi
        armed=1
        printf 'GPU_DIAGNOSTICS_READY %s\n' "$out"
        exit 0
    fi
    sleep .25
done
echo "Guest clock or log stream readiness unavailable. See $launcher and $out" >&2
exit 1
