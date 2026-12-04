#!/system/bin/sh
# SPDX-License-Identifier: MIT
set -e
G=/data/local/chroots/debian-arm64/rootfs/root/p1/guest
T=/data/local/tmp/xnu/payload-new.tar
P=/data/local/tmp/xnu/payload.img
TARGET=79970304
cd "$G"
tar -cf "$T" .
SZ=$(stat -c %s "$T")
echo "tar_size=$SZ"
dd if=/dev/zero of="$T" bs=1 count=1 seek=$((TARGET - 1)) 2>/dev/null
echo "padded_size=$(stat -c %s "$T")"
cat "$T" > "$P"
echo "payload_size=$(stat -c %s "$P")"
md5sum "$T" "$P"
echo BUILD_PAYLOAD_DONE
