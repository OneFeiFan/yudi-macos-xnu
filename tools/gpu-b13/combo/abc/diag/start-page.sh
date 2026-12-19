set -eu
. /data/local/tmp/yudi-combo-ring-@TAG@/diag/session.sh

preflight
test -s "$t/fd.log" && test -s "$t/layer.name" && test -s "$t/host-during.log" || exit 95
grep -Fq "darwin console: YUDI_RUN_READY_$run" "$t/host-during.log" || exit 95
case "$1" in
    240)
        test -s "$t/geometry-ready" && test -s "$t/geometry-window" || exit 95
        read -r geometry_tag geometry_pid geometry_id extra < "$t/geometry-ready" || exit 95
        test -n "$geometry_tag" && test -z "$extra" &&
            test "$geometry_pid $geometry_id" = "$(cat "$t/geometry-window")" &&
            grep -Fq "$geometry_tag GEOMETRY_READY $geometry_pid $geometry_pid 1 $geometry_id " "$t/geometry.log" || exit 95
        suffix=; phase=safari-launch;;
    90) suffix=-post; phase=post-unlock-animation
        grep -q 'restore: page and WebGL advanced' "$t/run240.log" || exit 95
        grep -q '^240 observed ' "$t/page-watch.log" || exit 95;;
    *) exit 2;;
esac
test ! -e "$t/run$1.pid"
if [ "$1" = 240 ] && [ ! -s "$t/page-watch.pid" ];then
    nohup setsid sh "$q/page-watch.sh" </dev/null >"$t/page-watch.log" 2>&1 & echo $! >"$t/page-watch.pid"
fi
kill -0 "$(cat "$t/page-watch.pid")"
sh "$cap" phase "$run" "$phase" idle
nohup setsid sh "$q/run$1.sh" </dev/null >"$t/run$1.log" 2>&1 & echo $! >"$t/run$1.pid"
sleep .3
kill -0 "$(cat "$t/run$1.pid")"
test ! -e "$out/guest-fault" && test ! -e "$out/incident" && test ! -e "$out/finished" || exit 42
url="http://127.0.0.1:18937/stress.html?seconds=$1&load=150&seed=20261202&beacon=/metrics&run=$run$suffix"
printf '%s\n' "/bin/launchctl asuser @UID@ /usr/bin/sudo -u @LOGIN@ /usr/bin/open -a Safari '$url'" |
    sh "$q/collect-gpu-guest-incident.sh" console-send "$run" || {
        sh "$cap" guest-fault "$run" "TEST_TARGET_INVALID launch $1"; exit 43; }
