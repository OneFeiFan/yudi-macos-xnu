set -eu
. /data/local/tmp/yudi-combo-ring-@TAG@/diag/session.sh
preflight
first=$(head -1 "$t/fd.log"|cut -d' ' -f1)
test -n "$first"
for sec in 240 90;do
  while test ! -e "$out/incident" && test ! -e "$out/guest-fault" && test ! -e "$out/finished"; do
    if tail -n 800 "$t/host-during.log" |awk -v start="$first" -v n="$sec" 'index($0,"darwin console: YD_MET " n " finish completed ") {sub(/^\[ */,"");if($1+0>start)found=1} END{exit !found}';then
      read phase mode <"$out/phase"
      case "$phase" in safari*|video*|webgl*|post-video|post-unlock-animation|restore-both) sh "$cap" phase "$run" safari-done idle;; esac
      echo "$sec observed $(cut -d' ' -f1 /proc/uptime) $phase $mode";break
    fi
    sleep .7
  done
done
