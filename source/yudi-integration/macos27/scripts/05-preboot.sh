#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# 05-preboot.sh —— 把 Preboot 卷里 cryptex1/current/{os,app}.dmg 展开成 Cryptexes/{OS,App}
#
# 前置：
#   1) apfs.ko 已 insmod（读写支持）
#   2) 先把 Preboot 卷只读挂到 /mnt/mac-preboot：
#        LOS=$(losetup --find --show -o 524308480 --sizelimit 44107001856 <disk>)
#        mount -t apfs -o ro,vol=1 $LOS /mnt/mac-preboot
#   3) DISK 默认 /path/to/yudi-workspace/projects/yudi-macos-xnu/tart-work/disk-boot.raw，可用环境变量覆盖
#
# 期望结果：Preboot 卷使用量 31G -> 38G；Cryptexes/OS 6672 个文件、App 2664 个
set -euo pipefail
DISK=${DISK:-/path/to/yudi-workspace/projects/yudi-macos-xnu/tart-work/disk-boot.raw}
PRE_UUID=${PRE_UUID:-B1C12A9D-4029-4518-BD7A-58F9F2A50DB5}
PRE=/mnt/mac-preboot/$PRE_UUID/cryptex1/current
OSDMG="$PRE/os.dmg"
APPDMG="$PRE/app.dmg"
MP=/mnt/apfs-preboot
MO=/mnt/apfs-src-os
MA=/mnt/apfs-src-app

echo "== checks =="
[ -f "$DISK" ] || { echo "missing $DISK"; exit 1; }
[ -f "$OSDMG" ] || { echo "missing $OSDMG"; exit 1; }
[ -f "$APPDMG" ] || { echo "missing $APPDMG"; exit 1; }
lsmod | grep -q '^apfs ' || {
  echo "apfs.ko not loaded; trying to load"
  KO=${APFS_KO:-$(find /path/to/yudi-workspace/projects/yudi-gki/kernel-sources/work/builds/apfs-ko-build -name apfs.ko 2>/dev/null | head -1)}
  [ -n "$KO" ] || { echo "apfs.ko not found"; exit 1; }
  insmod "$KO"
}
mkdir -p "$MP" "$MO" "$MA"
mountpoint -q "$MP" && { echo "$MP already mounted"; exit 1; }
mountpoint -q "$MO" && { echo "$MO already mounted"; exit 1; }
mountpoint -q "$MA" && { echo "$MA already mounted"; exit 1; }

LOOPD=$(losetup --find --show --offset 524308480 --sizelimit 44107001856 "$DISK")
LOOPO=$(losetup --find --show --read-only "$OSDMG")
LOOPA=$(losetup --find --show --read-only "$APPDMG")
cleanup() {
  umount "$MP" 2>/dev/null || true
  umount "$MO" 2>/dev/null || true
  umount "$MA" 2>/dev/null || true
  losetup -d "$LOOPA" 2>/dev/null || true
  losetup -d "$LOOPO" 2>/dev/null || true
  losetup -d "$LOOPD" 2>/dev/null || true
}
trap cleanup EXIT

mount -t apfs -o ro "$LOOPO" "$MO"
mount -t apfs -o ro "$LOOPA" "$MA"
mount -t apfs -o readwrite,vol=1 "$LOOPD" "$MP"
echo "== before =="
df -h "$MP"
[ -d "$MO/System/Library/dyld" ] || { echo "OS cryptex tree missing dyld"; exit 1; }

echo "== rsync OS =="
rsync -aH --numeric-ids --sparse "$MO/" "$MP/Cryptexes/OS/" > /tmp/rsync-os.log 2>&1 || { echo "rsync OS failed"; tail -20 /tmp/rsync-os.log; exit 1; }
echo "== rsync App =="
rsync -aH --numeric-ids --sparse "$MA/" "$MP/Cryptexes/App/" > /tmp/rsync-app.log 2>&1 || { echo "rsync App failed"; tail -20 /tmp/rsync-app.log; exit 1; }
sync
echo "== after =="
df -h "$MP"
umount "$MP"; umount "$MO"; umount "$MA"
losetup -d "$LOOPA" "$LOOPO" "$LOOPD"
trap - EXIT

echo "== verify read-only =="
LOOPR=$(losetup --find --show --read-only --offset 524308480 --sizelimit 44107001856 "$DISK")
mount -t apfs -o ro,vol=1 "$LOOPR" "$MP"
echo "dyld files:"
ls -l "$MP/Cryptexes/OS/System/Library/dyld/" | head
echo "OS files: $(find "$MP/Cryptexes/OS" -type f | wc -l)"
echo "App files: $(find "$MP/Cryptexes/App" -type f | wc -l)"
df -h "$MP"
umount "$MP"
losetup -d "$LOOPR"
echo "PREBOOT_WRITE_DONE"
