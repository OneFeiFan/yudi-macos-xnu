#!/system/bin/sh
set -eu
s=/data/local/tmp/xnu-native-e2e-test
x=$(cat /sys/class/misc/xnufb/dev)
m=$(cat /sys/class/misc/yudi-dma16/dev)
exec "$s/enter-desktop-ns.sh" /bin/sh -c '
    set -eu
    mknod -m 600 /dev/xnufb c "${1%:*}" "${1#*:}"
    mknod -m 600 /dev/yudi-dma16 c "${2%:*}" "${2#*:}"
    export XNUFB_DEVICE=/dev/xnufb XDG_RUNTIME_DIR=/run
    export VK_DRIVER_FILES=/usr/share/vulkan/icd.d/freedreno_icd.aarch64.json
    export YUDI_GPU_FRAME_LOG="/mac/visible-ab/$3.frames.csv"
    export LD_LIBRARY_PATH=/tmp/yudi-github-20261207
    exec /tmp/yudi-github-20261207/display-bridge /run/display.sock /mac/no-raw-fallback 1280 800 /mac/input-in
' sh "$x" "$m" "$1"
