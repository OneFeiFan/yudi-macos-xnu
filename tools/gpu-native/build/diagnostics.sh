#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Build the REC probes in a new private staging directory. No device access.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../../.."
[[ $# == 1 ]] || { echo 'usage: diagnostics.sh NEW_OUTPUT' >&2; exit 2; }
src=source/yudi-integration/diagnostics
tool=tools/gpu-native/launch
out=$(realpath -m "$1")
[[ ! -e "$out.tgz" && ! -L "$out.tgz" ]] || exit 2
mkdir -m 700 "$out"
cc=${CC:-aarch64-linux-gnu-gcc}
"$cc" -static -Os -Wall -Werror -s -o "$out/source-reader" "$tool/read-frame.c"
"$cc" -static -Os -Wall -Werror -s -DYUDI_RECOVERY_SCANOUT -o "$out/panel-reader" "$tool/read-frame.c"
for file in arm-gpu-diagnostics capture-gpu-first-fault capture-gpu-first-frame collect-gpu-guest-incident forward-gpu-guest-log send-rec-console; do
    install -m 700 "$src/$file.sh" "$out/"
done
install -m 700 "$tool/panel.sh" "$out/"
cd "$out"
for file in *.sh; do sh -n "$file"; done
LC_ALL=C sha256sum *.sh *-reader > sha256
tar --owner=0 --group=0 --numeric-owner --mtime=@0 --sort=name -czf "$out.tgz" *.sh *-reader sha256
sha256sum "$out.tgz"
