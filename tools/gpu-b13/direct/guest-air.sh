#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Build an opt-in CLI in a disposable paired source export. No bundle install.
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: guest-air.sh NEW_OUT [--prepare-only]}
mkdir "$out"
out=$(cd "$out" && pwd)
python3 -B "$src/../prepare.py" --fki-loans "$out/paired"
b="$out/paired/source/xnulinux/gpu/xnu-m2v-remote"
(cd "$b"; git apply --no-index --check "$src/guest-air.patch"; git apply --no-index "$src/guest-air.patch")
cp "$src/guest-reader.mm" "$b/"
if [[ ${YUDI_TU_SERVER:-0} == 1 ]]; then bash "$src/mark-session.sh" "$b"; fi
if [[ ${2:-} == --prepare-only ]]; then exit 0; fi
xcrun --sdk macosx metal -c "$src/surface.metal" -o "$out/surface.air"
xcrun --sdk macosx metallib "$out/surface.air" -o "$out/surface.metallib"
bash "$b/build-metal-guest.sh" "$out/guest"
(cd "$out"; shasum -a 256 surface.metallib guest/cli/metal-surface)
