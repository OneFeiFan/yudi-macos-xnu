#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Adapted from xnulinux-gpu macos27/scripts/04-verify.sh.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
"$2" "$root/lib/verify_disk.py" "$1"
sgdisk -v "$1"
