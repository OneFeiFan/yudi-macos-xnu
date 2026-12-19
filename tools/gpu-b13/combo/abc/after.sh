set -euo pipefail
. ./session.sh
bash phase.sh 90 &
pid=$!
for j in {1..55};do
 test -f "$G12/combo-90.log" && if printf 'test -s %s/run90.pid && test ! -e %s/incident\n' "$Y" "$O"|a; then break;fi
 kill -0 "$pid" || exit 1;sleep 2
done
bash phase.sh finish
wait "$pid"
