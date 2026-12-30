#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build a fresh offline candidate. Individual steps also support incremental work.
set -euo pipefail
umask 077
export LC_ALL=C
cd "$(dirname "$0")/../../.."
if [[ $# != 1 || -e $1 || -L $1 ]]; then
    echo 'Usage: bash tools/gpu-native/build/payload.sh out/NEW_DIRECTORY' >&2
    exit 2
fi
work=$(realpath -m "$1")
[[ $work == "$PWD/out/"* ]] || { echo 'choose a new path below out/' >&2; exit 2; }
for name in KIT STOCK TREE NET PEN ROUTE POWER CONTROL APP PREVIOUS MODULES ACK OLD_SYMVERS CONTROL_MODULE STATION TURNIPMETAL ANLAND VULKAN; do
    [[ -e ${!name:-} ]] || { echo "missing build input $name" >&2; exit 2; }
done
mkdir -p "$work"
n=tools/boot-menu/wifi/native
python3 -IB "$n/link.py" "$KIT" "$STOCK" "$TREE" "$NET" "$PEN" "$ROUTE" "$POWER" "$CONTROL" "$APP" "$PREVIOUS" "$work/linked"
python3 -IB "$n/pair.py" "$work/linked" "$work/gpu-kc" --nfs --gpu "$TURNIPMETAL"
python3 -IB "$n/build.py" module "$MODULES" "$ACK" "$OLD_SYMVERS" "$CONTROL_MODULE" "$work/modules" --gpu
python3 -IB "$n/build.py" wpa "$STATION" "$work/station"
bash tools/boot-menu/share/build.sh "$STATION" "$work/share"
bash tools/gpu-native/build/service.sh "$work/service"
python3 -IB tools/boot-menu/trackpad/stage.py "$work/panel"
python3 -IB tools/boot-menu/trackpad/bridge.py "$KIT" "$ANLAND" "$VULKAN" "$work/bridge"
python3 -IB tools/boot-menu/rec-tools/pack.py "$work/helpers"
mkdir "$work/bluetooth"
(
    cd tools/boot-menu/bluetooth
    GOOS=linux GOARCH=arm64 CGO_ENABLED=0 go build -trimpath -buildvcs=false -ldflags='-s -w -buildid=' -o "$work/bluetooth/yudi-bt" .
)
python3 -IB tools/gpu-native/build/kit.py "$work" "$work/native"
