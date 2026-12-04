#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Adapted from xnulinux-gpu macos27/scripts/02-assemble.sh.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
layers=$1
work=$2
python=$3
manifest="$root/data/layers.tsv"

lz4=$(cc -print-file-name=liblz4.so.1)
if [ ! -f "$lz4" ]; then
    printf '%s\n' "Missing liblz4.so.1 in the compiler's library search path" >&2
    exit 1
fi
cc -O2 -o "$work/bv41" "$root/bin/bv41.c" "$lz4"
: > "$work/asif.img"
while read -r index _encoded_size _encoded_hash decoded_size _decoded_hash; do
    name=$(printf '%02d' "$index")
    if ! "$work/bv41" "$layers/$name.bin" "$work/.part.raw" 2>"$work/decode.log"; then
        printf 'Layer %s failed to decode\n' "$name" >&2
        cat "$work/decode.log" >&2
        exit 1
    fi
    actual_size=$(stat -c%s "$work/.part.raw")
    if [ "$actual_size" != "$decoded_size" ]; then
        printf 'Layer %s decoded to %s bytes, expected %s\n' "$name" "$actual_size" "$decoded_size" >&2
        exit 1
    fi
    cat "$work/.part.raw" >> "$work/asif.img"
    rm "$work/.part.raw"
done < "$manifest"

"$python" "$root/lib/check_asif.py" "$manifest" "$work/asif.img"
