#!/system/bin/sh
# xnu6g_noset.sh - copy of xnu6g.sh with the redundant device-wide
# `setenforce 0` removed (the system is already Permissive at boot).
D=/data/local/tmp/xnu
DISK=${DISK:-mac2.img}
case "$1" in
start)
  echo 1 > /proc/sys/kernel/sysrq 2>/dev/null
  echo 1 > /proc/sys/kernel/printk 2>/dev/null
  echo 0 > /proc/sys/kernel/panic_on_rcu_stall 2>/dev/null
  echo -n "$D" > /sys/module/firmware_class/parameters/path
  dmesg -C 2>/dev/null || dmesg -c >/dev/null 2>&1
  cd "$D" || exit 1
  : > console-in 2>/dev/null
  : > input-in 2>/dev/null
  : > fb.raw 2>/dev/null
  rm -f keystore.bin
  dd if=/dev/zero of=keystore.bin bs=1M count=1 2>/dev/null
  for f in /proc/irq/[0-9]*/smp_affinity_list; do echo "0-3" > "$f" 2>/dev/null; done
  echo "f" > /proc/irq/default_smp_affinity 2>/dev/null
  for f in /dev/cpuset/cpus /dev/cpuset/effective_cpus /dev/cpuset/*/cpus /dev/cpuset/*/effective_cpus; do
    [ -e "$f" ] && echo "0-3" > "$f" 2>/dev/null
  done
  insmod xnu.ko mode=3 cpus=4 cpu_first=4 ram_mb=6000 image=kc.bin trustcache=trustcache.bin disk=$DISK \
    root_uuid=49BC9FF5-8118-4EA9-BF64-A17FFA8A427C boot_uuid=B1C12A9D-4029-4518-BD7A-58F9F2A50DB5 \
    preboot_uuid=B1C12A9D-4029-4518-BD7A-58F9F2A50DB5 \
    console_in="$D/console-in" input_in="$D/input-in" fb_dump="$D/fb.raw" fb_live_ms=16 \
    keystore="$D/keystore.bin" hostdisk="$D/payload.img" hostdisk_rw=0 quiet_console=1 perf=1 \
    bootargs="\"-v amfi_get_out_of_my_way=1 lp-sip0=0x802 panic_on_crash_disabled=1 nojop_all=1\""
  echo "insmod rc=$?"
  ;;
*)
  echo "usage: xnu6g_noset.sh start"
  ;;
esac
