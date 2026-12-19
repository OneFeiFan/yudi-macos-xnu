#!/system/bin/sh
# Source this fragment after the working session, $b, $run, $out, $t and $hp
# have been verified. Use "finder" or "restore" and a fresh run directory.
start_host_trace() {
    case "$1" in finder|restore|expand|shrink) ;; *) return 2;; esac
    case "$hp" in ''|*[!0-9]*) return 2;; esac
    case "$run" in ''|*[!0-9a-zA-Z_-]*) return 2;; esac
    test "$hp" = "$(cat "$b.host.pid")" &&
    same_host || return 3
    test -f "$out/ready" && ! test -e "$out/finished" && ! test -e "$out/guest-fault" && ! test -e "$out/incident" || return 4
    local phase=$1 dir=/sys/kernel/tracing/instances/yudi-submit-$run-$1
    (
        set -eu
        umask 077
        cd "$t"
        test ! -e "$phase.ready" && test ! -e "$phase.stop" && test ! -e "$phase.trace" || exit 5
        mkdir "$dir"
        trap 'echo 0 > "$dir/tracing_on"; rmdir "$dir"' EXIT
        echo 0 > "$dir/tracing_on"
        echo 1024 > "$dir/buffer_size_kb"
        event() {
            test -w "$dir/events/$1/filter"
            echo "$2" > "$dir/events/$1/filter"
            echo 1 > "$dir/events/$1/enable"
        }
        # set_event_pid would hide wakeups and switches from other CPUs.
        event raw_syscalls/sys_enter "common_pid == $hp && (id == 63 || id == 64)"
        event raw_syscalls/sys_exit "common_pid == $hp && (id == 63 || id == 64)"
        # The KGSL caller is now a thread of a child renderer, never the FKI reader.
        # Record all submit/context events. Match with pid/tid snapshots offline.
        for name in kgsl_issueibcmds kgsl_context_create kgsl_context_destroy; do
            echo 1 > "$dir/events/kgsl/$name/enable"
        done
        event sched/sched_switch "prev_pid == $hp || next_pid == $hp"
        event sched/sched_wakeup "pid == $hp"
        cat "$dir/trace_clock" > "$phase.clock"
        echo 1 > "$dir/tracing_on"
        echo "$hp" > "$phase.ready"
        for it in $(seq 1 225);do
            if [ -e "$out/incident" ] || [ -e "$out/finished" ] || [ -e "$out/guest-fault" ] || [ -e "$phase.stop" ];then break;fi
            sleep .10
        done
        echo 0 > "$dir/tracing_on"
        sed -E 's/(NR (63|64) \([^,]+),.*/\1)/;s/prev_comm=.* prev_pid=/prev_pid=/;s/next_comm=.* next_pid=/next_pid=/;s/sched_wakeup: .*pid=/sched_wakeup: pid=/' "$dir/trace" > "$phase.trace"
        echo TRACE_END
    ) >"$t/$1.trace-status" 2>&1 & tracepid=$!
    for it in $(seq 1 20);do test -s "$t/$1.ready" && return 0; sleep .1;done
    cat "$t/$1.trace-status"
    return 6
}
