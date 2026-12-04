#!/system/bin/sh
# post-boot 快速体检：CMA、daemon 持有量、失败计数、桥/控制台状态
P=""
for q in $(pidof vgpu_daemon 2>/dev/null); do P=$q; break; done
if [ -n "$P" ]; then
  T=0; N=0
  for f in /proc/$P/fdinfo/*; do
    grep -qa exp_name "$f" || continue
    s=$(grep -a '^size' "$f" 2>/dev/null | head -1 | awk '{print $2}')
    [ -n "$s" ] && T=$((T+s)) && N=$((N+1))
  done
  echo "DAEMON_PID $P"
  echo "DAEMON_CONTIG_BYTES $T FDS $N"
else
  echo "DAEMON_PID none"
fi
grep -i cma /proc/meminfo
echo -n "CMA_FAILS "; dmesg | grep -ac 'cma_alloc.*failed'
echo -n "CONSOLE_LINES "; dmesg | grep -ac 'darwin console'
echo -n "UPTIME "; cut -d' ' -f1 /proc/uptime
dmesg | grep -a 'darwin console' | grep -aE 'WSCHG_|COCHG_|CRASHNEW_|WATCH_BOOT' | tail -5
