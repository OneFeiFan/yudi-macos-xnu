#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
mkdir -m 700 -- "$1"
aarch64-linux-gnu-gcc -I/usr/include/libdrm -std=gnu11 -Os -Wall -Wextra -Werror -fstack-protector-strong \
    -ffunction-sections -fdata-sections -pthread -static -Wl,--gc-sections,-z,noexecstack \
    "$here/yudi-cover.c" -o "$1/yudi-cover"
aarch64-linux-gnu-strip "$1/yudi-cover"
