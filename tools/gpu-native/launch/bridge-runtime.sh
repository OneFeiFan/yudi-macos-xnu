#!/system/bin/sh
# SPDX-License-Identifier: MIT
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
    "$P/bin/display-bridge" "${YUDI_RECOVERY_SOCKET:?REC only}" \
    "$E/no-raw-fallback" 1280 800 "$E/input"
