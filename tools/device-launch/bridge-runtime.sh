#!/system/bin/sh
# Display bridge from a self-contained runtime bundle, without a chroot.
#
# Usage: bridge-runtime.sh RUNTIME_DIR TAG
#
# RUNTIME_DIR is a release directory laid out as bin/, lib/ and share/ by
# tools/package-runtime-bundle.sh. TAG names the session, as start.sh passes it.
set -eu
P=${1:?runtime directory}
TAG=${2:?session tag}
LIB=$P/lib
RUN=$P/run
E=${YUDI_STATE_DIR:?missing bound state directory}
mkdir -p "$RUN"

dev=$(cat /sys/class/misc/xnufb/dev)
mknod -m 600 /dev/xnufb c "${dev%:*}" "${dev#*:}" 2>/dev/null || true
dev=$(cat /sys/class/misc/yudi-dma16/dev)
mknod -m 600 /dev/yudi-dma16 c "${dev%:*}" "${dev#*:}" 2>/dev/null || true

export XNUFB_DEVICE=/dev/xnufb XDG_RUNTIME_DIR="$RUN"
export VK_DRIVER_FILES="$P/share/freedreno_icd.json"
export YUDI_GPU_FRAME_LOG="$E/visible-ab/$TAG.frames.csv"
exec "$LIB/ld-linux-aarch64.so.1" --library-path "$LIB" \
    "$P/bin/display-bridge" "${YUDI_RECOVERY_SOCKET:-/data/local/tmp/display_daemon.sock}" \
    "$E/no-raw-fallback" 1280 800 "$E/input"
