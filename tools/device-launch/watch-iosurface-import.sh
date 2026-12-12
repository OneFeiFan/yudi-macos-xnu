#!/system/bin/sh
set -eu
set -o pipefail
s=${YUDI_STATE_DIR:?missing bound state directory}
r=$s/visible-ab
tag=$1
trace=$2
test "$3" = observe || exit 2
seconds=${4:-600}
start=$(cat "$r/$tag.start")
marker="YUDI_STARTUP_CAPTURE_READY $tag"
timeout "$seconds" dmesg -w |
awk -v t="$start" -v marker="$marker" '
    index($0, marker) { print; fflush(); next }
    (substr($0,2)+0)>=t && /GPU hang detected|gpu fault ctx|adreno-smmu|opcode error|gpu skipcmd|gpu reset|Denying core dump for pid [0-9]+ \(WindowServer\)|Kernel panic|XNU panic|YUDI_DESKTOP_ANIMATION_|direct selections|CPU pixel copies|repeated direct|darwin console: admin 501$/ { print; fflush() }
' |
while IFS= read -r line; do
    printf '%s\n' "$line"
    case "$line" in
        *"$marker"*)
            printf '%s\n' "$line" > "$r/$tag.watch.ready"
            ;;
        *'gpu fault ctx'*)
            if test ! -f "$r/$tag.trace-fault"; then
                cp "$trace/trace" "$r/$tag.trace-fault"
                cat /sys/module/yudi_dma16/parameters/pool_stats > "$r/$tag.pool-at-fault"
            fi
            ;;
        *'Denying core dump for pid '*' (WindowServer)'*|*'Kernel panic'*|*'XNU panic'*)
            test ! -f "$r/$tag.trace-exit" || exit
            cp "$trace/trace" "$r/$tag.trace-exit"
            cat /sys/module/yudi_dma16/parameters/pool_stats > "$r/$tag.pool-at-exit"
            printf '%s\n' "$line" > "$r/$tag.exit-trigger"
            # Observation must leave the session and the first fault intact.
            printf 'WATCH_EXIT_CAPTURED session=%s\n' "$tag"
            exit 0
            ;;
    esac
done
