#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Local private materials only. No device, activation, upload or network.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../../../../.."
[[ ( $# == 1 || $# == 2 ) && $1 =~ ^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$ ]] || {
    echo 'usage: package.sh NEW_NAME [VERIFIED_IMAGE_DIR]' >&2
    exit 2
}
Y=tools/boot-menu/wifi/queue/assoc
U=out/rec-wifi-assoc
O=out/rec-wifi-on-kit/$1
B="$O/final"
kit="$B/installer"
S=out/rec-join-1228/local-set
args=()
if [[ $# == 2 ]]; then args+=(--reuse-image "$2"); fi
[[ $(realpath -m "$O") == "$PWD/$O" && -d private/independent-1227 ]]
mkdir -p out/rec-wifi-on-kit
mkdir "$O"
export TMPDIR="$PWD/$O"
nice -n 15 python3 -IB "$Y/kit.py" "${args[@]}" "$B" 2>&1 | tee "$O/build.log"
nice -n 15 python3 -IB "$kit/prepare.py" --rec-tune --rec-all-cpus --rec-cache "$kit/rec-memory" \
  --rec-state private/independent-1227 --firmware "$S/firmware" --output "$B/prepared" \
  --rec-guest "$S/guest" --rec-inputs "$S/bridge" "$B/image" "$S/pen" "$S/scan" \
  --rec-wlan out/rec-wifi-return/guest --rec-files --rec-power out/rec-shift-1228/power \
  --rec-switch "$U/overlay/projection" \
  --rec-desktop-wifi "$U/guest" out/rec-desklife-1228/ui 2>&1 | tee "$O/kit-final.log"
nice -n 15 python3 -IB tests/test_fox_wifi_assoc_kit.py "$B" >"$O/pair.partial"
mv "$O/pair.partial" "$O/pair.json"
cat "$O/pair.json"
