set -eu
. /data/local/tmp/yudi-combo-ring-@TAG@/diag/session.sh
preflight
first=$(head -1 "$t/fd.log" | cut -d' ' -f1)
now(){ cut -d. -f1 /proc/uptime; }
healthy(){ test ! -e "$out/incident" && test ! -e "$out/guest-fault" && test ! -e "$out/finished" && test "$(cat /sys/module/xnu/parameters/input_in)" = "$E/input" || exit 42; }
at(){ while [ $(now) -lt $((start+$1)) ];do healthy;sleep .8;done; healthy; echo "$(now) $*"; }
snap(){ healthy; screencap -p "$t/$1.png"; dumpsys SurfaceFlinger --latency "$(cat "$t/layer.name")" > "$t/$1.latency"; }
phase(){ healthy;sh "$cap" phase "$run" "$1" "$2"; }
play(){ send_guest "cd /private/var/tmp/$run && /bin/sh runner.sh $1-before"; }
for k in $(seq 1 135);do
  healthy
  start=$(awk -v s="$first" '/darwin console: YD_MET 240 start running /{sub(/^\[ */,"");if($1+0>s){print int($1);exit}}' "$t/host-during.log")
  if test -n "$start";then break;fi
  sleep 1
done
test -n "$start" || { sh "$cap" guest-fault "$run" "TEST_TARGET_INVALID missing start"; exit 43; }
echo started "$start"
phase safari-first-frame active
at 6;phase safari-live active; snap webgl240


# Only the benchmark drives windows. No production changes.
target_pid=0; target_id=0
fail_target(){
    echo "TEST_TARGET_INVALID $*" >&2
    healthy
    sh "$cap" guest-fault "$run" "TEST_TARGET_INVALID $*"
    exit 43
}
send_guest(){
    healthy
    printf '%s\n' "$1" | YUDI_GPU_DIAG_CONSOLE="$E/console" sh "$q/collect-gpu-guest-incident.sh" console-send "$run" || fail_target send
}
validate_bounds(){
    # stage, pid front count id x y w h dw dh
    stage=$1; shift
    [ "$#" -eq 10 ] || return 1
    for field in "$@";do case "$field" in ''|*[!0-9]*) return 1;; esac;done
    [ "$1" -gt 1 ] && { [ "$target_pid" = 0 ] || [ "$target_pid" = "$1" ]; } || return 1
    case "$stage" in minimized|hidden|minimized2|hidden2) [ "$target_pid" != 0 ] && [ "$3" = 0 ];return;; esac
    [ "$1" = "$2" ] && [ "$3" = 1 ] && [ "$4" -gt 0 ] || return 1
    [ "$target_id" = 0 ] || [ "$target_id" = "$4" ] || return 1
    left=$5; top=$6; width=$7; height=$8; dw=$9; shift 9; dh=$1
    [ "$width" -gt 12 ] && [ "$height" -gt 12 ] && [ $((left+width)) -le "$dw" ] && [ $((top+height)) -le "$dh" ] || return 1
    x=$((left+width-2)); y=$((top+height-2))
}
observe(){
    # During a minimize transition CGWindow may still list the same window.
    # Re-sample its state only. Never send the gesture a second time.
    local step=$1 n=0 limit=$(($(now)+14))
    while :; do
        healthy
        n=$((n+1))
        observe_once "$step" "$n" && return 0
        test "$(now)" -lt "$limit" && test "$n" -lt 6 || fail_target "$step not settled"
        sleep .35
    done
}
observe_once(){
    stamp="WIN_$run-$1"
    if [ "$2" != 1 ];then stamp="$stamp-try$2";fi
    send_guest "echo $stamp \$(/bin/sh /private/var/tmp/$run/geometry)"
    for k in $(seq 1 32);do
        healthy
        geom=$(tail -n 1200 "$t/host-during.log" | awk -v mark="$stamp " '{
    pos=index($0,mark)
    if (!pos) next
    prefix=substr($0,1,pos-1)
    record=substr($0,pos+length(mark))
    if (prefix ~ /echo[[:space:]]*$/ || record ~ /[^0-9 ]/) next
    n=split(record,fields," ")
    if (n!=10) next
    if (seen && result!=record) ambiguous=1
    result=record; seen=1
}
END {if (ambiguous) print "ambiguous"; else if(seen) print result}')
        if [ -n "$geom" ];then
            echo "$(now) $stamp $geom"
            case "$geom" in *[!0-9\ ]*) fail_target "$1 malformed";;esac
            stage=$1
            if ! validate_bounds "$stage" $geom; then
                set -- $geom
                [ "$#" = 10 ] && [ "$1" = "$target_pid" ] || fail_target "$stage mismatch"
                case "$stage:$3:$4" in
                    minimized:1:"$target_id"|minimized2:1:"$target_id"|restored:0:0|restored2:0:0)
                        echo "transition $stage same Safari pid=$1 target=$target_id"
                        return 1 ;;
                esac
                fail_target "$stage mismatch"
            fi
            if [ "$target_id" = 0 ];then set -- $geom; target_pid=$1; target_id=$4;fi
            return 0
        fi
        sleep .16
    done
    fail_target "$1 no_reply"
}
viewport(){
    awk -v s="$start" '/darwin console: YD_MET 240 .* running /{sub(/^\[ */,"");if($1+0>=s)a=$(NF-1) " " $NF}END{print a}' "$t/host-during.log"
}
check_resize(){
    for k in $(seq 1 24);do
        healthy
        current=$(viewport)
        if [ "$current" != "$old_view" ];then
            case "$current" in ""|*[!0-9\ ]*) fail_target viewport;; esac
            set -- "$1" $current
            [ "$#" = 3 ] || fail_target viewport
            if [ "$1" = expand ];then
                [ "$2" -ge "$old_w" ] && [ "$3" -ge "$old_h" ] || fail_target wrong_direction
            else
                [ "$2" -le "$old_w" ] && [ "$3" -le "$old_h" ] || fail_target wrong_direction
            fi
            if [ "$2" = "$old_w" ] || [ "$3" = "$old_h" ];then
                echo "$(now) intermediate $old_view -> $current"
                sleep .35
                continue
            fi
            echo "$(now) viewport $1 $old_view -> $current"
            return 0
        fi
        sleep .35
    done
    fail_target viewport_unchanged
}
resize(){
    action=$1
    repeat=${2:-}
    observe "$action$repeat"
    old_view=$(viewport)
    case "$old_view" in ""|*[!0-9\ ]*) fail_target viewport;;esac
    set -- $old_view
    [ "$#" = 2 ] && [ "$1" -eq "$width" ] && [ "$2" -le "$height" ] || fail_target bounds
    old_w=$1;old_h=$2
    if [ "$action" = expand ]; then
        back_x=$x;back_top=$top
        if [ "$repeat" = 2 ];then echo "$old_view" >"$t/pre-second.view"; fi
        set -- $((x+(dw-1-x)*2/3))
        [ "$1" -gt "$x" ] && [ "$top" -gt 45 ] || fail_target no_space
    else
        set -- "$back_x"
        [ "$1" -lt "$x" ] && [ "$back_top" -gt "$top" ] || fail_target no_change
    fi

    ev(){ printf "$1" >>"$E/input"; }
    move_to(){
       xx=$((($1*32767+(dw-1)/2)/(dw-1))); yy=$((($2*32767+(dh-1)/2)/(dh-1)))
       ev "$(printf '\\003\\000\\000\\000\\%03o\\%03o\\000\\000\\003\\000\\001\\000\\%03o\\%03o\\000\\000\\000\\000\\000\\000\\000\\000\\000\\000' $((xx%256)) $((xx/256)) $((yy%256)) $((yy/256)))"
       sleep .09
    }
    drag_edge(){
        sx=$1; sy=$2; dx=$3; dy=$4
        healthy;move_to "$sx" "$sy"
        sleep .26; healthy
        ev '\001\000\020\001\001\000\000\000\000\000\000\000\000\000\000\000'
        sleep .25
        for i in $(seq 1 5);do
            if ! (healthy); then
                if test "$(cat /sys/module/xnu/parameters/input_in)" = "$E/input"; then
                    ev '\001\000\020\001\000\000\000\000\000\000\000\000\000\000\000\000'
                fi
                exit 42
            fi
            move_to $((sx+(dx-sx)*i/5)) $((sy+(dy-sy)*i/5))
        done
        sleep .34
        ev '\001\000\020\001\000\000\000\000\000\000\000\000\000\000\000\000'
        sleep .55
    }
    midx=$((left+width/2)); midy=$((top+height/2))
    # Keep the bottom edge out of the gesture. macOS may clamp it near the Dock.
    if [ "$action" = expand ];then
        goal=$((top-55))
        test "$goal" -ge 45 || goal=45
        test "$goal" -lt "$top" || fail_target top_clearance
    else
        goal=$((back_top+4))
        test "$goal" -gt "$top" || fail_target top_return
    fi
    goal_x=$1; initial_h=$height
    drag_edge "$((x+1))" "$midy" "$goal_x" "$midy"
    sleep .44
    drag_edge "$midx" "$((top+1))" "$midx" "$goal"
    sleep .55
    observe "settled-$action$repeat"
    if [ "$width" -eq "$old_w" ];then
        echo "retry missing horizontal edge only, same window $target_id"
        drag_edge "$((x+1))" "$((top+height/2))" "$goal_x" "$((top+height/2))"
    fi
    if [ "$height" -eq "$initial_h" ];then
        echo "retry missing vertical edge only, same window $target_id"
        drag_edge "$midx" "$((top+1))" "$midx" "$goal"
    fi

    check_resize "$action"
}
at 36
. "$q/host-roundtrip.sh"
start_host_trace expand || fail_target expand_trace
at 38;phase safari-expand active
resize expand
at 50; touch "$t/expand.stop";snap expand
at 71;start_host_trace shrink || fail_target shrink_trace
at 73;phase safari-shrink active
resize shrink
at 84;touch "$t/shrink.stop";snap shrink
at 116;phase minimize-safari idle
observe before_min
healthy
printf '%s' 'AQB9AAEAAAABADIAAQAAAAAAAAAAAAAAAQAyAAAAAAABAH0AAAAAAAAAAAAAAAAA' |base64 -d >>"$E/input"
sleep 2
observe minimized
at 126;snap finder
at 146
. "$q/host-roundtrip.sh"
start_host_trace restore || { sh "$cap" guest-fault "$run" 'restore trace unavailable'; exit 96; }
at 148;phase restore-safari idle
observe hidden
send_guest '/bin/launchctl asuser @UID@ /usr/bin/sudo -u @LOGIN@ /usr/bin/open -a Safari'
sleep 1
observe restored
at 154;touch "$t/restore.stop";phase video-before active;play video
at 166; snap video-before;play progress
at 191;play progress
at 200;phase webgl-resize-2 active
resize expand 2
at 208;phase safari-shrink-2 active
resize shrink 2
at 217;phase safari-min2 idle
observe before_min2
echo "second resize: $(cat "$t/pre-second.view") -> $(viewport)"
healthy
printf '%s' 'AQB9AAEAAAABADIAAQAAAAAAAAAAAAAAAQAyAAAAAAABAH0AAAAAAAAAAAAAAAAA' |base64 -d >>"$E/input"
sleep 2
observe minimized2
snap finder2
at 225;phase restore-safari-2 idle
observe hidden2
send_guest '/bin/launchctl asuser @UID@ /usr/bin/sudo -u @LOGIN@ /usr/bin/open -a Safari'
sleep 1
observe restored2
at 232;phase restore-both active; snap restore
at 242
# A hidden page resumes with a new sample. Check both counters after the final hide.
awk -v start="$start" '
/darwin console: YD_MET 240 / {
    sub(/^\[ */,"")
    if($1+0 < start)next
    if(/ visibility running / && ($1+0 - start) >= 215) {
       if(!hidden){before=$(NF-3); frame=$(NF-7); webgl=$(NF-6); hidden=1}
       else if($(NF-3)+0 > before+0) resumed=1
    }
    if(resumed && / (sample running|finish completed) / &&
       $(NF-7)+0 > frame+0 && $(NF-6)+0 > webgl+0 && $(NF-5)=="ready" && $(NF-4)==0) progressed=1
}
END{if(!progressed)exit 43; print "restore: page and WebGL advanced"}' "$t/host-during.log" || fail_target final_visibility
cat "$t/page-watch.log";tail -1 "$t/fd.log"
