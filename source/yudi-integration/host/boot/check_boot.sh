#!/system/bin/sh
echo -n UPTIME=; cut -d' ' -f1 /proc/uptime
grep -i cma /proc/meminfo
echo -n CMA_FAILS=; dmesg | grep -ac 'cma_alloc.*failed'
echo -n WX=; dmesg | grep -ac 'Data/Stack execution'
echo -n CONSOLE=; dmesg | grep -ac 'darwin console'
echo -n XNUD=; dmesg | grep -ac XnuDisplay
echo -n WSCHG=; dmesg | grep -ac 'WSCHG_'
dmesg | grep -a 'darwin console' | grep -aE 'WSCHG_|COCHG_|CRASHNEW_' | tail -4
for P in $(pidof vgpu_daemon); do
  F=/proc/$P/root/dev/shm/vkr-contig-budget
  if [ -f "$F" ]; then
    echo -n BUDGET_BYTES=; od -An -tu8 "$F"
    break
  fi
done
echo -n BUDGET_EXCEEDED=; grep -ac 'budget exceeded' /data/local/chroots/debian-arm64/rootfs/root/p1/vgpu_daemon.log 2>/dev/null
echo -n FALLBACK=; grep -ac 'falling back' /data/local/chroots/debian-arm64/rootfs/root/p1/vgpu_daemon.log 2>/dev/null
echo -n XNUID=; ps -A -o PID,NAME 2>/dev/null | grep -c xnu-cpu
echo -n INSMOD=; ps -A -o PID,NAME 2>/dev/null | grep -c insmod
