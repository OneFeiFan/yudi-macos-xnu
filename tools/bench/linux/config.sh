#!/bin/sh
# SPDX-License-Identifier: MIT
# usage: config.sh SOURCE: the tablet's 5.10.272 sources for a virtual board.
# Trimmed, without LTO, CFI and MODVERSIONS, with a simulated radio and USB port.
set -eu
cd "$1"
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu-
# The archive leaves out directories that a Kconfig file still names.
i=0
while f=$(make gki_defconfig 2>&1 | grep -oE "can't open file \"[^\"]+" | sed 's/.*"//') && [ -n "$f" ]; do
    mkdir -p "$(dirname "$f")"; touch "$f"; i=$((i+1)); [ "$i" -lt 60 ]
done
# Checks of structure sizes that hold for the shipped configuration only.
grep -rlE 'BUILD_BUG_ON\(sizeof\(struct (perf_event|perf_event_context|net|netns_nf)\) *!=' net kernel |
    xargs -r sed -i -E 's/BUILD_BUG_ON\(sizeof\(struct (perf_event|perf_event_context|net|netns_nf)\) *!= *[0-9]+\);/;/'
sed -i 's/-std=gnu89/-std=gnu11/' Makefile
for o in LTO_CLANG_FULL LTO_CLANG_THIN CFI_CLANG SHADOW_CALL_STACK DEBUG_INFO DEBUG_INFO_BTF MODULE_SIG TRIM_UNUSED_KSYMS WERROR SOUND DRM \
    MEDIA_SUPPORT USB_STORAGE BT NFC CAN IIO HID INPUT_JOYSTICK INPUT_TOUCHSCREEN MMC SCSI_UFSHCD REMOTEPROC SLIMBUS SOUNDWIRE STAGING \
    INCREMENTAL_FS F2FS_FS EROFS_FS KVM VIRTUALIZATION DEBUG_KERNEL FTRACE KASAN UBSAN KFENCE GCOV_KERNEL DM_VERITY SECURITY_SELINUX MD \
    THERMAL LIBNVDIMM UNWIND_TABLES MODVERSIONS; do scripts/config -d "$o"; done
for o in LTO_NONE VIRTIO VIRTIO_PCI VIRTIO_MMIO VIRTIO_BLK VIRTIO_NET VIRTIO_CONSOLE SERIAL_AMBA_PL011 SERIAL_AMBA_PL011_CONSOLE PCI \
    PCI_HOST_GENERIC EXT4_FS TMPFS DEVTMPFS BLK_DEV_INITRD CFG80211 MAC80211 MAC80211_HWSIM WLAN WIRELESS PACKET TUN FKI NET_9P \
    NET_9P_VIRTIO 9P_FS OVERLAY_FS BRIDGE BINFMT_MISC RTC_DRV_PL031 GPIO_PL061 \
    USB_SUPPORT USB USB_GADGET USB_DUMMY_HCD USB_LIBCOMPOSITE USB_CONFIGFS USB_CONFIGFS_MASS_STORAGE CONFIGFS_FS; do scripts/config -e "$o"; done
scripts/config --set-str LOCALVERSION "" --set-str CMDLINE ""
make olddefconfig > /dev/null
grep -q '^CONFIG_FKI=y' .config && grep -q '^CONFIG_MAC80211_HWSIM=y' .config
