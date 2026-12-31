# SPDX-License-Identifier: MIT
# For the scenarios, in the Linux that hosts macOS.
load_macos() { # extra xnu.ko parameters...
    cp /mnt/fw/* /lib/firmware/
    insmod /mnt/stub.ko
    (insmod /mnt/xnu.ko mode=3 image=kc.bin cpus=1 cpu_first=1 ram_mb=1024 ram_min_mb=512 host_guard_mb=512 \
        quiet_console=0 yudi_copy_no_syscfg=1 disk=/disk.img ramdisk=root.img trustcache=root.img.tc "$@" \
        "bootargs=\"-v allow_legacy_mach_msg=1 ${BOOTARGS:-}\""; echo "BENCH insmod rc $?"; : > /ended) &
}
until_seen() { i=0; while [ $i -lt "$1" ] && ! dmesg | grep -q "$2"; do /bin/busybox usleep 500000; i=$((i+1)); done; }
until_ended() { i=0; while [ $i -lt "$1" ] && [ ! -e /ended ]; do /bin/busybox usleep 500000; i=$((i+1)); done; }
blank() { dd if=/dev/zero of=/disk.img bs=1 count=0 seek="$1" 2>/dev/null; }
