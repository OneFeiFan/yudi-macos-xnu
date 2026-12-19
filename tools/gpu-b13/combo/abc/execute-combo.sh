set -euo pipefail
. ./session.sh
grep -q 'panel=captured' "$G12/combo-arm.log"
grep -q 'source_fd=.* captured' "$G12/combo-arm.log"
if ! grep -q GEOMETRY_READY "$G12/combo-geometry.log";then
 grep -q 'outside measured margins' "$G12/combo-geometry.log"
 printf 'sh %s/diag/round.sh geometry-fix\n' "$Y"|a >"$G12/geom-correction-t.log" 2>&1 || { tail -4 "$G12/geom-correction-t.log";exit 2; }
 grep -q GEOMETRY_READY "$G12/geom-correction-t.log"
fi
bash phase.sh 240 &
pid=$!
for j in {1..65};do
  if grep -q SAFARI_STARTED "$G12/combo-240.log" 2>/dev/null;then break;fi
  kill -0 "$pid" || exit 1;sleep 1
done
grep -q SAFARI_STARTED "$G12/combo-240.log"
bash phase.sh lock
wait "$pid"
