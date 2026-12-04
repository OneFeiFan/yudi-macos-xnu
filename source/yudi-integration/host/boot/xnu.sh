#!/system/bin/sh
# xnu.sh - one-stop control for the xnulinux guest
# usage: xnu.sh start | stop | ui | status
D=/data/local/tmp/xnu
DISK=${DISK:-mac2.img}
case "$1" in
start)
  setenforce 0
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
  insmod xnu.ko mode=3 cpus=4 cpu_first=4 ram_mb=3800 image=kc.bin trustcache=trustcache.bin disk=$DISK \
    root_uuid=49BC9FF5-8118-4EA9-BF64-A17FFA8A427C boot_uuid=B1C12A9D-4029-4518-BD7A-58F9F2A50DB5 \
    preboot_uuid=B1C12A9D-4029-4518-BD7A-58F9F2A50DB5 \
    console_in="$D/console-in" input_in="$D/input-in" fb_dump="$D/fb.raw" fb_live_ms=16 \
    keystore="$D/keystore.bin" hostdisk="$D/payload.img" hostdisk_rw=0 quiet_console=1 perf=1 \
    bootargs="\"-v amfi_get_out_of_my_way=1 lp-sip0=0x802 panic_on_crash_disabled=1 nojop_all=1\""
  echo "insmod rc=$?"
  ;;
stop)
  echo 1 > /sys/module/xnu/parameters/stop_run 2>/dev/null
  for i in 1 2 3 4 5 6 7 8 9 10; do pidof insmod >/dev/null || break; sleep 1; done
  rmmod xnu 2>/dev/null
  pkill -f fbserve.sh 2>/dev/null
  pkill -9 -f fbsrv2 2>/dev/null
  pkill -9 -f tapsrv 2>/dev/null
  echo "stop done"
  ;;
ui)
  pkill -f fbserve.sh 2>/dev/null
  pkill -9 -f fbsrv2 2>/dev/null
  pkill -9 -f tapsrv 2>/dev/null
  sleep 1
  cd "$D" || exit 1
  setsid sh fbserve.sh >/dev/null 2>&1 < /dev/null &
  sleep 2
  am force-stop com.xn.fbview
  am start -n com.xn.fbview/.MainActivity >/dev/null
  sleep 2
  ss -tnp 2>/dev/null | grep 9876 | head -2
  echo "ui done"
  ;;
status)
  echo "module=$(lsmod | grep -c '^xnu') insmod=$(pidof insmod)"
  echo "fbsrv2=$(pidof fbsrv2) tapsrv=$(pidof tapsrv)"
  ss -ltnp 2>/dev/null | grep -E '9876|9877'
  ;;
*)
  echo "usage: xnu.sh start | stop | ui | status"
  ;;
esac
