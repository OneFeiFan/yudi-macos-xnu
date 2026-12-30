#!/bin/sh
# SPDX-License-Identifier: MIT
# The GPU service of the native path, in the kit next to boot-probe.sh, which starts it before xnu.ko.
# usage: gpu.sh start|status|stop KIT STATE
set -u
[ $# = 3 ] || { echo 'usage: gpu.sh start|status|stop KIT STATE' >&2; exit 2; }
kit=$2 state=$3 pid=$3/yudi-gpu.pid log=$3/yudi-gpu.log
module=${YUDI_GPU_MODULE:-/sys/module/yudi_gpu}

running() {
    p=$(cat "$pid" 2>/dev/null) || return 1
    case $p in ''|*[!0-9]*) return 1 ;; esac
    [ "$(readlink "/proc/$p/exe" 2>/dev/null)" = "$(readlink -f "$kit/bin/yudi-gpu")" ]
}
case $1 in
start)
    if running; then echo 'yudi-gpu runs already'; exit 0; fi
    [ -d "$module" ] || insmod "$kit/modules/yudi_gpu.ko" || { echo 'yudi_gpu.ko was not loaded' >&2; exit 1; }
    [ -f "$log" ] && mv -f "$log" "$log.1"
    setsid "$kit/bin/yudi-gpu" > "$log" 2>&1 < /dev/null &
    echo $! > "$pid"
    # It ends at once when KGSL or the module are not as it needs them.
    n=0
    while [ $n -lt 10 ]; do
        running && [ $n -ge 3 ] && { echo "YUDI_GPU_SERVICE pid=$(cat "$pid")"; exit 0; }
        sleep 0.1; n=$((n+1))
    done
    echo 'yudi-gpu ended:' >&2; cat "$log" >&2; exit 1 ;;
status)
    [ -d "$module" ] && echo module=loaded || echo module=missing
    running && echo "service=$(cat "$pid")" || echo service=stopped
    [ -f "$log" ] && tail -n 20 "$log"; exit 0 ;;
stop)
    # macOS loses its GPU by this. Only after it halted, or when nothing else helps.
    running || { echo 'yudi-gpu does not run'; exit 0; }
    kill -TERM "$(cat "$pid")"; n=0
    while running && [ $n -lt 50 ]; do sleep 0.1; n=$((n+1)); done
    running && { echo 'yudi-gpu did not end' >&2; exit 1; }
    rm -f "$pid"; exit 0 ;;
*) echo 'usage: gpu.sh start|status|stop KIT STATE' >&2; exit 2 ;;
esac
