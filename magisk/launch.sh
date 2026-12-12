#!/system/bin/sh
# SPDX-License-Identifier: MIT
set -eu

fail() {
    printf '%s\n' "$1" >&2
    exit 1
}

[ "$#" = 2 ] || fail "Usage: launch.sh --check|--start RUNTIME_ROOT"
mode=$1
case "$mode" in
    --check|--start) ;;
    *) fail "Usage: launch.sh --check|--start RUNTIME_ROOT" ;;
esac

[ -d "$2" ] || fail "Runtime directory is missing. Assemble and stage a release first."
runtime=$(cd -P "$2" && pwd)
owner=$(id -u)
[ "$(stat -c '%u:%a' "$runtime")" = "$owner:700" ] ||
    fail "Runtime directory must belong to the current user and have mode 0700."
config=$runtime/active.conf
[ -f "$config" ] && [ ! -L "$config" ] ||
    fail "Missing regular active.conf file in the runtime directory."
[ "$(stat -c '%u:%a' "$config")" = "$owner:600" ] ||
    fail "active.conf must belong to the current user and have mode 0600."

revision=
expected_sha=
while IFS='=' read -r key value || [ -n "$key" ]; do
    case "$key" in
        ''|\#*) ;;
        revision)
            [ -z "$revision" ] && [ -n "$value" ] || fail "Invalid or duplicate revision."
            revision=$value
            ;;
        launcher_sha256)
            [ -z "$expected_sha" ] && [ -n "$value" ] || fail "Invalid or duplicate launcher_sha256."
            expected_sha=$value
            ;;
        *) fail "Unknown active.conf field." ;;
    esac
done < "$config"

case "$revision" in
    ''|.*|*[!A-Za-z0-9._-]*) fail "Invalid release revision." ;;
esac
case "$expected_sha" in
    *[!0-9a-f]*) fail "Expected a lowercase SHA-256 digest." ;;
esac
[ "${#expected_sha}" = 64 ] || fail "Expected a 64-character SHA-256 digest."

release=$runtime/releases/$revision
[ "$(readlink -f "$release")" = "$release" ] && [ -d "$release" ] ||
    fail "Release directory is missing or resolves outside its expected path."
[ "$(stat -c '%u:%a' "$release")" = "$owner:700" ] ||
    fail "Release directory must belong to the current user and have mode 0700."
launcher=$release/start.sh
[ -f "$launcher" ] && [ ! -L "$launcher" ] ||
    fail "Missing regular release start.sh file."
case "$(stat -c '%u:%a' "$launcher")" in
    "$owner:600"|"$owner:700") ;;
    *) fail "start.sh must belong to the current user and be private." ;;
esac
result=$(sha256sum "$launcher")
[ "${result%% *}" = "$expected_sha" ] || fail "Launcher SHA-256 mismatch."

printf 'Runtime release %s verified.\n' "$revision"
if [ "$mode" = --start ]; then
    [ "$runtime" = /data/adb/yudi-macos ] && [ "$owner" = 0 ] ||
        fail "Launch requires the Android runtime directory and root."
    [ ! -e "$runtime/.upgrade-pending" ] || fail "Finish or restore the pending runtime update first."
    if [ -d /sys/module/xnu ]; then
        printf 'The macOS runtime is already loaded.\n'
        exit 0
    fi
    # action.sh execs this private shell. Only move this task, before the
    # signed launcher forks the host, the module loader and their workers.
    read_groups() {
        cpu_group=
        cpuset_group=
        while IFS=: read -r _ controllers group; do
            case ",$controllers," in
                *,cpu,*) cpu_group=$group ;;
                *,cpuset,*) cpuset_group=$group ;;
            esac
        done < "/proc/$$/cgroup"
    }
    read_groups
    set -- /system/bin/sh "$launcher"
    if [ "$cpu_group" != /system ] || [ "$cpuset_group" != / ]; then
        # KernelSU manager actions inherit the app's scheduler groups.
        # Do not start XNU with a partial or unverified handoff.
        [ -n "$cpuset_group" ] && [ -n "$cpu_group" ] &&
            [ -x /system/bin/setsid ] || fail "Missing yudi CPU groups or setsid."
        printf '%s\n' "$$" > /dev/cpuset/tasks || fail "Cannot join the host cpuset."
        printf '%s\n' "$$" > /dev/cpuctl/system/tasks || fail "Cannot join the host CPU group."
        read_groups
        [ "$cpu_group" = /system ] && [ "$cpuset_group" = / ] ||
            fail "Host CPU groups did not take effect."
        # A manager action may have no process group or session. Preserve
        # the launcher's exit status without tying its workers to the UI.
        set -- /system/bin/setsid -w "$@"
    fi
    exec "$@"
fi
