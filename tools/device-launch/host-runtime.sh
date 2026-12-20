#!/system/bin/sh
# Host GPU daemon from a self-contained runtime bundle, without a chroot.
#
# Usage: host-runtime.sh RUNTIME_DIR [host]
#
# RUNTIME_DIR is a release directory laid out as bin/, lib/ and share/ by
# tools/package-runtime-bundle.sh. YUDI_TRACE=1 turns the diagnostic channels
# on (submit history, IB probes, allocation tracing); the default keeps them
# off so a normal desktop run does not fill host.log.
set -eu
P=${1:?runtime directory}
LIB=$P/lib
RUN=$P/run
mkdir -p "$RUN"

dev=$(cat /sys/class/misc/xnu-hostcall/dev)
mknod -m 600 /dev/xnu-hostcall c "${dev%:*}" "${dev#*:}" 2>/dev/null || true
cd "$RUN"
if [ -f "$P/GRAPHICS" ]; then
    test "$(cat "$P/GRAPHICS")" = b13
    test -c /dev/xnu-hostcall && test -c /dev/dma_heap/system || exit 2
    export YUDI_M2V_MULTI=1 YUDI_M2V_LD="$LIB/ld-linux-aarch64.so.1" YUDI_M2V_LIB="$LIB"
    export VK_DRIVER_FILES="$P/share/freedreno_icd.json"
    export MESA_SHADER_CACHE_DIR="$RUN" XDG_RUNTIME_DIR="$RUN" HOME="$RUN"
    export METAL2VULKAN_ENCODER_TIMES=yudi YUDI_M2V_TRACE=1
    exec "$YUDI_M2V_LD" --library-path "$LIB" "$P/bin/xm2v-hostcall" \
        "$LIB/libvulkan.so.1" "$VK_DRIVER_FILES" "$RUN"
fi

# Only the legacy VirGL host uses private heaps. The bridge opens its own scanout device.
dev=$(cat /sys/class/misc/yudi-dma16/dev)
mknod -m 600 /dev/yudi-dma16 c "${dev%:*}" "${dev#*:}" 2>/dev/null || true
if [ -r /sys/class/misc/yudi,normal-fast/dev ]; then
    dev=$(cat /sys/class/misc/yudi,normal-fast/dev)
    mknod -m 600 /dev/yudi,normal-fast c "${dev%:*}" "${dev#*:}" 2>/dev/null || true
fi
if [ -r /sys/class/misc/fki-carve/dev ]; then
    dev=$(cat /sys/class/misc/fki-carve/dev)
    mknod -m 600 /dev/fki-carve c "${dev%:*}" "${dev#*:}" 2>/dev/null || true
fi

export YUDI_KGSL_NATIVE_BO=1 YUDI_KGSL_PUBLISH_GUEST_IBS=1 YUDI_KGSL_GUARD_GUEST_IBS=1
export YUDI_KGSL_PREEMPT_STYLE=ringbuffer
export VIRGL_FKI_GROUP_FAST_FALLBACK=1 VIRGL_FKI_HEAP=/dev/yudi-dma16
export VIRGL_FKI_HEAP_FALLBACK=1 VIRGL_FKI_HEAP_MIN_BYTES=3145728
# Paired KC builds can map scattered host pages, including x420 surfaces.
# Retain grouped-first for unpaired deployments. The renderer also checks
# the capability on each client before it admits scattered mappings.
export VIRGL_FKI_VIDEO_GROUP_FIRST=${VIRGL_FKI_VIDEO_GROUP_FIRST:-1}
export YUDI_SCANOUT_EXPORT_SOCKET="$RUN/scanout.sock"
export VK_DRIVER_FILES="$P/share/freedreno_icd.json"
if [ "${YUDI_TRACE:-0}" = 1 ]; then
    export VIRGL_LOG_LEVEL=info VIRGL_KGSL_TRACE_ALLOC=1
    export YUDI_KGSL_SUBMIT_HISTORY=1 NCTX_IB_CHECK=1 NCTX_IB_SCAN=1
fi
exec "$LIB/ld-linux-aarch64.so.1" --library-path "$LIB" \
    "$P/bin/vgpu-daemon-m2v-fence" --hostcall -vv
