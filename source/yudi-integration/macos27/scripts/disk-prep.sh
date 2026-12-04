#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# disk-prep.sh —— 挂 Data 卷（vol=4, rw）并写入 xnulinux 需要的守护进程/plist
#
# 前置：apfs.ko 已 insmod；DISK 默认 /path/to/yudi-workspace/projects/yudi-macos-xnu/tart-work/disk-boot.raw
# 写入内容见 disk-prep.py：root shell、pmset、禁屏保、禁用 watchdog 等、sysctl.conf、键盘类型
set -u
DISK=${DISK:-/path/to/yudi-workspace/projects/yudi-macos-xnu/tart-work/disk-boot.raw}
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
LOS=$(losetup --find --show --offset 524308480 --sizelimit 44107001856 "$DISK") || exit 1
mkdir -p /mnt/apfs-data
if ! mount -t apfs -o readwrite,vol=4 "$LOS" /mnt/apfs-data; then
  echo "DATA_RW_MOUNT_FAILED"; losetup -d "$LOS"; exit 2
fi
echo "DATA_RW_MOUNT_OK"
python3 "$SCRIPT_DIR/disk-prep.py" /mnt/apfs-data
rc=$?
if [ "$rc" -ne 0 ]; then
  echo "PREP_FAILED rc=$rc"
  sync
  umount /mnt/apfs-data
  losetup -d "$LOS"
  exit 3
fi
echo "prep_rc=0"
ls -l /mnt/apfs-data/Library/LaunchDaemons/xnulinux.shell.plist \
      /mnt/apfs-data/private/etc/sysctl.conf \
      /mnt/apfs-data/Library/Preferences/com.apple.keyboardtype.plist 2>&1
sync
umount /mnt/apfs-data
losetup -d "$LOS"
echo DONE
