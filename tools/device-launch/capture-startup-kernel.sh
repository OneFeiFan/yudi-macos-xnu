#!/system/bin/sh
set -eu
set -o pipefail
seconds=$1
printf 'KERNEL_CAPTURE seconds=%s max_bytes=67108864 source=dmesg-follow\n' "$seconds" >&2
# Preserve the existing ring as well as new messages, without clearing it.
timeout "$seconds" dmesg -w | head -c 67108864
