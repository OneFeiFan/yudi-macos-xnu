#!/system/bin/sh
set -eu
. /data/local/tmp/yudi-combo-ring-@TAG@/diag/session.sh
[ -e "$out/ready" ] || exit 94
i=$(cat "$b.insmod.pid")
app=$(pidof "$c" |cut -d' ' -f1)
test -r "/proc/$app/stat" && test -r "/proc/$i/stat"
echo 'uptime phase host bridge consumer xnu system_ticks idle_ticks avail_kib' > "$t/usage.log"
echo 'uptime phase pid ppid starttime user_ticks sys_ticks rss_pages' > "$t/host-processes.log"
n=0
while [ ! -e "$out/finished" ] && [ -e "$out/ready" ] && [ -d "/proc/$hp" ]; do
   read now _ </proc/uptime
   read phase mode <"$out/phase" || phase=idle
   if [ -r "/proc/$hp/task/$hp/children" ]; then
       children=$(cat "/proc/$hp/task/$hp/children")
   else
       children=$(ps -A -o PID,PPID |awk -v h="$hp" '$2==h {print $1}')
   fi
   # The owner spawns all renderers on the hostcall thread. Include live renderers
   # and ticks accrued by the owner from reaped children. Sample CPU independently
   # of fd ownership. Keep the original nine-field format for measure.py.
   (
       cat /proc/stat /proc/meminfo
       cat "/proc/$hp/stat" "/proc/$bp/stat" "/proc/$app/stat" "/proc/$i/stat"
       for p in $children; do cat "/proc/$p/stat" 2>/dev/null || :; done
   ) | awk -v time="$now" -v label="$phase" -v h="$hp" -v b="$bp" -v a="$app" -v i="$i" -v report="$t/host-processes.log" '
       $1=="cpu" {for(j=2;j<=9;j++) tot+=$j; idle=$5+$6}
       $1=="MemAvailable:" {avail=$2}
       $1 ~ /^[0-9]+$/ && $2 ~ /^\(/ {
           p=$1; sub(/^.*[)] /,"")
           if(p==h || $2==h) {
               host+=$12+$13
               if(p==h){host+=$14+$15; owner=1}
               print time,label,p,$2,$20,$12,$13,$22 >> report
           } else {
               cpu[p]=$12+$13
           }
       }
       END {if (owner && (b in cpu) && (a in cpu) && (i in cpu) && tot && avail)
             printf "%s %s %.0f %.0f %.0f %.0f %.0f %.0f %.0f\n",time,label,host,cpu[b],cpu[a],cpu[i],tot,idle,avail;
             else exit 1}
   ' >> "$t/usage.log" || { echo "telemetry stopped $now"; exit 1; }
   # Deduplicate shared DMA-BUF descriptors across owner and renderers by inode.
   (for p in "$hp" $children; do cat /proc/"$p"/fdinfo/* 2>/dev/null || :; done) |
     awk -v t="$now" -v l="$phase" '
     function save() { if (dma && ino && sz && !seen[ino]++){ n++; total+=sz; if (sz==27672576 || sz==27688960) big++ } }
     /^pos:/{ save(); ino=0; sz=0; dma=0 }
     /^ino:/{ino=$2} /^size:/{sz=$2} /^exp_name:/{dma=1}
     END { save(); printf "%s %s %.0f %d %d\n",t,l,total,n,big }' >> "$t/fd.log"
   if [ "$n" -eq 0 ] || [ "$n" -eq 3 ]; then
       for p in "$hp" $children; do
           tids=$(ls -1 /proc/"$p"/task 2>/dev/null |tr '\n' ' ')
           echo "$now pid=$p tids=$tids" >> "$t/host-threads.log"
       done
   fi
   n=$(((n+1)%4))
   sleep 1
done
