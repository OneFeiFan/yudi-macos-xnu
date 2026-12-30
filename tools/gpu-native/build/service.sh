#!/bin/bash
# SPDX-License-Identifier: MIT
# Compiles yudi-gpu and yudi-gpu-probe for the tablet, static. usage: service.sh OUTPUT_DIR
set -eu
host=$(cd "$(dirname "$0")/../host" && pwd)
mkdir -p "$1"
for name in main:yudi-gpu probe:yudi-gpu-probe; do
    ${CC:-aarch64-linux-gnu-gcc} -static -O2 -Wall -Wextra -Werror -o "$1/${name#*:}" "$host/${name%:*}.c" "$host/serve.c"
    file "$1/${name#*:}" | grep -q 'ARM aarch64.*statically linked'
done
(cd "$1" && sha256sum yudi-gpu yudi-gpu-probe)
