#!/system/bin/sh
set -eu
base=$1
role=$2
shift 2
status=$base.$role.status
child=
child_start=
record() {
    read -r now _ </proc/uptime
    printf 'uptime=%s %s\n' "$now" "$*" >> "$status"
}
forward_signal() {
    signal=$1
    if test -n "$child" && test -r "/proc/$child/stat"; then
        current_start=$(awk '{sub(/^[0-9]+ [(].*[)] /, ""); print $20}' "/proc/$child/stat" 2>/dev/null) || return 0
        if test "$current_start" = "$child_start"; then
            kill -"$signal" "$child" 2>/dev/null || true
        fi
    fi
}
finish() {
    code=$?
    record "event=supervisor_exit exit_code=$code"
}
trap finish EXIT
trap 'record event=signal signal=TERM; forward_signal TERM' TERM
trap 'record event=signal signal=INT; forward_signal INT' INT
record "event=supervisor_start pid=$$ boot_id=$(cat /proc/sys/kernel/random/boot_id)"
printf 'command' >> "$status"
printf ' %s' "$@" >> "$status"
printf '\n' >> "$status"
"$@" &
child=$!
if test -r "/proc/$child/stat"; then
    child_start=$(awk '{sub(/^[0-9]+ [(].*[)] /, ""); print $20}' "/proc/$child/stat" 2>/dev/null) || child_start=
fi
printf '%s\n' "$child" > "$base.$role.pid"
printf '%s\n' "$child_start" > "$base.$role.starttime"
{
    printf 'pid=%s starttime=%s\n' "$child" "$child_start"
    readlink "/proc/$child/exe" || true
    if test -r "/proc/$child/cmdline"; then
        tr '\0' ' ' < "/proc/$child/cmdline" 2>/dev/null || true
    fi
    printf '\n'
} > "$base.$role.identity"
record "event=worker_start pid=$child starttime=$child_start"
set +e
wait "$child"
exit_code=$?
while kill -0 "$child" 2>/dev/null; do
    wait "$child"
    exit_code=$?
done
set -e
record "event=worker_exit pid=$child exit_code=$exit_code"
exit "$exit_code"
