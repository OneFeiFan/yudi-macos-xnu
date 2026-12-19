#!/system/bin/sh
set -eu
q=/data/local/tmp/yudi-combo-ring-@TAG@/diag
. "$q/session.sh"
preflight
start=$(cat "$t/unlock-submit.time")
before=$(cat "$t/unlock-presented")
# The old completed page becomes visible after login. Mark it idle only if a
# fresh browser visibility event and actual shared presentation both arrived.
for n in $(seq 1 80);do
    test ! -e "$out/incident" && test ! -e "$out/guest-fault" && test ! -e "$out/finished" || exit 42
    grep -q '^unlock active' "$out/phase" || exit 0
    if awk -v start="$start" '/darwin console: YD_MET 240 visibility completed / {sub(/^\[ */,"");if($1+0>start && $(NF-7)>0 && $(NF-6)>0 && $(NF-5)=="ready" && $(NF-4)==0)ok=1}END{exit !ok}' "$t/host-during.log" &&
       tail -n 20 "$b.bridge.log" | awk -v before="$before" '/^source=shared .*host_uploads=0 /{for(i=1;i<=NF;i++)if($i~/^presented=/)p=substr($i,11)}END{exit !(p+0>before+0)}';then
        test ! -e "$t/unlocked.png" && grep -q '^unlock active' "$out/phase" || exit 0
        sh "$q/setup.sh" phase post-unlock-static idle
        echo 'Shared output and Safari visibility restored'
        exit 0
    fi
    sleep .5
done
echo 'No fresh visibility signal. Check the actual front window and phase.'
exit 95
