set -eu
. /data/local/tmp/yudi-combo-ring-@TAG@/diag/session.sh
end=$(($(cut -d. -f1 /proc/uptime)+1880))
pids="$(cat "$b.insmod.pid") $(ps -A -o PID,NAME |awk '$2=="[xnu-cpu]"||$2=="xnu-cpu"{print $1}')"
set -- $pids
test $# = 4 || { echo "missing vcpus $pids";exit 90; }
files=""
for pid in "$@";do files="$files /proc/$pid/stat";done
while ! test -e "$out/finished" && test "$(cut -d. -f1 /proc/uptime)" -lt "$end";do
 read phase mode <"$out/phase"; read now _ </proc/uptime
 awk -v t="$now" -v ph="$phase" '{printf "%s %s %s %s %s %s\n", t,ph,$1,$14+$15,$39,$22}' $files
 sleep 1
done
