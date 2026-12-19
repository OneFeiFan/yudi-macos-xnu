#!/bin/bash
set -eu
a(){ adb_device shell -T "su -c 'sh -s'"; }
Y=/data/local/tmp/yudi-combo-ring-@TAG@
S=@DISK@.yudi
B=$S/visible-ab/@SESSION@
O=/data/local/tmp/xnu-native-e2e-test/first-fault/combo-ring-@TAG@
stage(){
 case "$1" in
 arm|archive|prepare|geometry|240|lock|unlock-start|unlock-submit|unlock-done|90|finish) ;;
 *) return 8;;
 esac
 log="$G12/combo-$1.log"
 test ! -e "$log"
 printf 'exec sh %s/diag/round.sh %s\n' "$Y" "$1" |a >"$log" 2>&1 || { rc=$?;tail -10 "$log" |cut -c1-166;return $rc; }
 echo "OK $1"
 tail -3 "$log"|cut -c1-172
}
sched(){
 { echo "set -- $1";cat "$T10/sched.sh"; }|a >"$T10/sched-$1.log" 2>&1
}
