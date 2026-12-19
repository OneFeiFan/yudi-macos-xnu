#!/bin/bash
set -euo pipefail
cd "$T10"
source session.sh
case "$1" in
 arm|archive|prepare|geometry|unlock-start|unlock-submit|unlock-done|finish|lock) stage "$1";;
 240|90)
   stage "$1";sched "$1";;
 status)
   printf 'sh %s/diag/round.sh status\n' "$Y"|a |head -10|cut -c1-176;;
 pulse)
   printf 'set -eu\ncd %s\ncat %s/phase\nfor f in %s/incident %s/guest-fault;do if test -e "$f";then echo FIRST_FAULT;exit 42;fi;done\ncat /proc/uptime; tail -1 %s.frames.csv;grep -a "YD_MET .* running " host-during.log|tail -1|cut -c1-135;tail -2 run%s.log|cut -c1-117\n' "$Y" "$O" "$O" "$O" "$B" "${2:-240}" |a;;
esac
