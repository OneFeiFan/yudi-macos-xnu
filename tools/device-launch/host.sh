#!/system/bin/sh
set -eu
test "$(toybox sha256sum /data/local/chroots/debian-arm64/rootfs/tmp/yudi-github-20261207/libvirglrenderer.so.1 | cut -d ' ' -f 1)" = b6b2f16f0e032c475c146cf4eb140992b664191de2d3f4d81d7c6a3cb32d4c59
hc=$(cat /sys/class/misc/xnu-hostcall/dev)
dm=$(cat /sys/class/misc/yudi-dma16/dev)
fast=$(cat /sys/class/misc/yudi,normal-fast/dev)
carve=$(cat /sys/class/misc/fki-carve/dev)
heap=$(stat -c '%t:%T' /dev/dma_heap/qcom,user-contig)
display=$(stat -c '%t:%T' /dev/dma_heap/qcom,display)
exec /data/local/chroots/debian-arm64/enter-anland-ns /bin/sh -c '
    set -eu
    mknod -m 600 /dev/xnufb c "${7%:*}" "${7#*:}"
    mknod -m 600 /dev/xnu-hostcall c "${1%:*}" "${1#*:}"
    mknod -m 600 /dev/yudi-dma16 c "${2%:*}" "${2#*:}"
    mknod -m 600 /dev/yudi,normal-fast c "${8%:*}" "${8#*:}"
    mknod -m 600 /dev/fki-carve c "${3%:*}" "${3#*:}"
    mknod -m 600 /dev/dma_heap/qcom,user-contig c "$((0x${4%:*}))" "$((0x${4#*:}))"
    mknod -m 600 /dev/dma_heap/qcom,display c "$((0x${5%:*}))" "$((0x${5#*:}))"
    cd /tmp/yudi-scanout-lease
    export LD_LIBRARY_PATH="/tmp/yudi-github-20261207" YUDI_KGSL_NATIVE_BO=1 YUDI_KGSL_PUBLISH_GUEST_IBS=1 YUDI_KGSL_GUARD_GUEST_IBS=1 YUDI_KGSL_SUBMIT_HISTORY=1 VIRGL_LOG_LEVEL=info VIRGL_KGSL_TRACE_ALLOC=1 YUDI_KGSL_PREEMPT_STYLE=ringbuffer
    export VIRGL_FKI_GROUP_FAST_FALLBACK=1 VIRGL_FKI_HEAP=/dev/yudi-dma16 VIRGL_FKI_HEAP_FALLBACK=1 VIRGL_FKI_HEAP_MIN_BYTES=3145728 VIRGL_FKI_VIDEO_GROUP_FIRST=1
    if [ "$6" = host ]; then
        export YUDI_SCANOUT_EXPORT_SOCKET=/tmp/yudi-scanout-lease/scanout.sock; export VK_DRIVER_FILES=/usr/share/vulkan/icd.d/freedreno_icd.aarch64.json; exec /tmp/yudi-github-20261207/vgpu-daemon-m2v-fence --hostcall -vv
    fi
    state=$(mktemp -d /run/yudi-large.XXXXXX)
    ./vgpu_daemon_native --socket "$state/sock" --test-fki-pages -vv &
    gpu=$!
    trap '"'"'kill -TERM "$gpu" 2>/dev/null || true; wait "$gpu" 2>/dev/null || true'"'"' EXIT
    for _ in 1 2 3 4 5; do
        [ -S "$state/sock" ] && break
        sleep 1
    done
    for size in 16777216 29360128 67108864; do
        printf "YUDI_FKI_BLOB_SIZE=%s\n" "$size"
        YUDI_TEST_BLOB_BYTES="$size" python3 ./smoke.py "$state/sock"
    done
' sh "$hc" "$dm" "$carve" "$heap" "$display" "$1" "$(cat /sys/class/misc/xnufb/dev)" "$fast"
