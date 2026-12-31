#!/system/bin/sh
set -eu

# Called by the first-fault collector. Only sample existing buffers.
out=$1
kind=$2
case "$kind" in
pixel-preflight|first-frame) ;;
pixel-sample-*)
    case "${kind#pixel-sample-}" in ''|-*|*[!a-zA-Z0-9_-]*) exit 2 ;; esac
    ;;
*) exit 2 ;;
esac
sample=$out/$kind
if ! mkdir "$sample" 2>/dev/null; then
    case "$kind" in
    pixel-sample-*) exit 1 ;;
    *) test -d "$sample"; exit ;;
    esac
fi
log=$sample/status.log
touch "$log"
trap 'printf "finished_uptime=%s\n" "$(cut -d " " -f 1 /proc/uptime)" >> "$log"; touch "$sample/finished"' EXIT
printf 'started_uptime=%s\n' "$(cut -d ' ' -f 1 /proc/uptime)" >> "$log"

{
    IFS= read -r session
    IFS= read -r bridge
    IFS= read -r bridge_start
} < "$out/frame-source"
frames=$session.frames.csv
proc_start() { sed 's/^.*) //' "/proc/$1/stat" 2>/dev/null | cut -d ' ' -f 20; }
record_frame() { tail -n 1 "$frames" > "$sample/$1"; }

bridge_matches() { [ "$(proc_start "$bridge")" = "$bridge_start" ]; }
read_buffers() {
    if ! bridge_matches; then
        printf 'buffers=bridge_changed\n' >> "$log"
        return
    fi
    reader=${YUDI_GPU_DIAG_READER:-/data/local/tmp/yudi-native-rollout-20261202/read-display-dmabuf}
    if [ ! -x "$reader" ]; then
        printf 'buffers=reader_unavailable\n' >> "$log"
        return
    fi
    # Fixed-shared bridge: executable, socket, raw fallback, width, height, input.
    geometry=$(tr '\000' '\n' < "/proc/$bridge/cmdline" | awk '
        $0 ~ /(^|\/)(mac-anland-fixed-shared([_-].*)?|mac-anland-wait-input-or-target|display-bridge)$/ {known=1; executable=NR}
        known && NR==executable+3 {w=$0} known && NR==executable+4 {h=$0}
        END {
            if (known && w ~ /^[0-9]+$/ && h ~ /^[0-9]+$/ && w>0 && h>0 && w*h*4<=67108864)
                printf "%d %d %.0f\n", w, h, w*h*4
        }'
    )
    if [ -z "$geometry" ]; then
        printf 'buffers=unknown_bridge_geometry\n' >> "$log"
        return
    fi
    set -- $geometry
    printf 'width=%s height=%s bytes=%s\n' "$1" "$2" "$3" >> "$log"
    count=0
    for info in "/proc/$bridge/fdinfo/"*; do
        bridge_matches || break
        [ -r "$info" ] || continue
        if ! awk -v want="$3" '
            $1=="size:" {n=$2}
            $1=="exp_name:" {x=$2}
            END {exit !(n==want && x=="yudi-dma16")}' "$info"; then
            continue
        fi
        fd=${info##*/}
        if timeout 3 "$reader" "$bridge" "$fd" > "$sample/source-$fd.bgra.part" &&
           [ "$(stat -c %s "$sample/source-$fd.bgra.part")" = "$3" ]; then
            mv "$sample/source-$fd.bgra.part" "$sample/source-$fd.bgra"
            printf 'source_fd=%s captured\n' "$fd" >> "$log"
        else
            printf 'source_fd=%s incomplete\n' "$fd" >> "$log"
        fi
        count=$((count + 1))
        [ "$count" -lt 3 ] || break
    done
    printf 'buffers_attempted=%s\n' "$count" >> "$log"
}
# A direct panel has one leased source and no post-scale target in RAM.
# Request a single diagnostic sample in the KMS owner so the surface is
# pinned until the read and both GETPLANE checks have completed.
if [ -s "$session.native.pid" ] && [ ! -e "$session.bridge.pid" ] &&
   [ "$(cat "$session.native.pid")" = "$bridge" ]; then
    bridge_matches || exit 1
    exe=$(readlink -f "/proc/$bridge/exe")
    case "$exe" in /data/adb/yudi-native/releases/kit-*/rec/yudi-native-display) ;; *) exit 1 ;; esac
    [ "$(cat /tmp/yudi-recovery-live/native.pid)" = "$bridge" ] || exit 1
    record_frame before.csv
    snap=$(mktemp -d /tmp/yudi-recovery-live/read-XXXXXX)
    "$exe" --sample "${snap##*-}"
    for t in $(seq 1 50); do
        if [ -s "$snap/done" ]; then break; fi
        sleep .04
    done
    record_frame after.csv
    if [ -s "$snap/done" ] && [ "$(stat -c %s "$snap/pixels")" = 4096000 ] && bridge_matches; then
        fd=$(awk -F'[= ]' '/^source_fd=[0-9]+ captured$/{print $2}' "$snap/done")
        [ -n "$fd" ] || exit 1
        cp "$snap/pixels" "$sample/source-$fd.bgra"
        cat "$snap/done" >> "$log"
        printf '%s\n' 'panel=captured' 'panel_source=direct_xr24_before_scaler_1280x800' \
           'pixel_frame_pair=both_mixers_same_fb' 'post_scaler_pixels=unavailable' >> "$log"
        rm "$snap/done" "$snap/pixels"
        rmdir "$snap"
        exit 0
    fi
    printf 'panel=unavailable\n' >> "$log"
    exit 1
fi
# PNG compression must not delay the three source reads. Overlap the two
# captures within the existing collection budget and join before publishing.
record_frame before.csv
case "${YUDI_GPU_DIAG_REC:-0}" in
    1) timeout 10 sh "$(dirname "$0")/panel.sh" "$sample" "$session" & ;;
    0) timeout 10 screencap -p "$sample/panel.png.part" & ;;
    *) exit 2 ;;
esac
panel_pid=$!
read_buffers
record_frame after.csv
panel_ok=0
if wait "$panel_pid"; then panel_ok=1; fi
if [ "$panel_ok" = 1 ] && [ "${YUDI_GPU_DIAG_REC:-0}" = 1 ]; then
    printf 'panel=captured\npanel_source=rec_kms_slots_rgbx_2880x1800\n' >> "$log"
elif [ "$panel_ok" = 1 ] && [ -s "$sample/panel.png.part" ]; then
    mv "$sample/panel.png.part" "$sample/panel.png"
    printf 'panel=captured\n' >> "$log"
else
    printf 'panel=unavailable\n' >> "$log"
fi

# The bridge can buffer CSV writes. Matching rows alone establish no live slot or serial.
if [ -s "$sample/before.csv" ] && cmp -s "$sample/before.csv" "$sample/after.csv" && bridge_matches; then
    printf 'frame_csv_tail=unchanged\n' >> "$log"
else
    printf 'frame_csv_tail=changed_or_unavailable\n' >> "$log"
fi

printf 'pixel_frame_pair=unverified_buffered_csv\n' >> "$log"

if [ "${YUDI_GPU_DIAG_REC:-0}" = 1 ] || ! command -v dumpsys >/dev/null 2>&1; then exit 0; fi
layer=$(timeout 3 dumpsys SurfaceFlinger --list | awk '/SurfaceView.*com[.]anland[.]consumer[.]yudisafefence/ {print; exit}')
if [ -n "$layer" ]; then
    printf '%s\n' "$layer" > "$sample/surfaceflinger-layer"
    timeout 3 dumpsys SurfaceFlinger --latency "$layer" > "$sample/surfaceflinger-latency.log" || true
fi
