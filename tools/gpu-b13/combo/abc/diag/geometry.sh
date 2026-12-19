#!/system/bin/sh
# Geometry ONLY. Use the same guest input and safe drag code as the 240s run.
set -eu
set -f
umask 077
. /data/local/tmp/yudi-combo-ring-@TAG@/diag/session.sh
preflight
op=$1
exec 8>"$t/geometry.lock"
flock -n 0 <&8 || exit 95
die(){ echo "GEOMETRY_NOT_READY $*" >&2; exit 95; }
healthy(){
    test ! -e "$out/guest-fault" && test ! -e "$out/incident" && test ! -e "$out/finished" || exit 42
    test ! -e "$t/run240.pid" && test ! -e "$t/run240.log" && test ! -e "$t/run90.pid" &&
        test ! -e "$t/page-watch.pid" && grep -qx 'finder-idle idle' "$out/phase" || exit 95
    test "$(cat /sys/module/xnu/parameters/input_in)" = "$E/input" || exit 93
    kill -0 "$(cat "$t/dmesg.pid")" && kill -0 "$(cat "$t/usage.pid")" || exit 94
}
healthy
test -s "$t/before240.png" && grep -q TRACE_END "$t/finder.trace-status" || exit 95
grep -Fq "darwin console: YUDI_RUN_READY_$run" "$t/host-during.log" || exit 95
tag=$(tr -d '-' </proc/sys/kernel/random/uuid)
log(){ echo "$tag $*" | tee -a "$t/geometry.log"; }
send(){ healthy; printf '%s\n' "$1" | sh "$q/collect-gpu-guest-incident.sh" console-send "$run"; }
# Only the first health open can have a zero-window transition. All
# subsequent probes retain the strict single-window identity check.
clock_cs(){ awk '{printf "%.0f\n",100*$1}' /proc/uptime; }
open_until=0
check_open_time(){
    if test "$open_until" -ne 0 && test "$(clock_cs)" -ge "$open_until"; then
        die 'no single health window within 10 seconds; use geometry-check'
    fi
}
pause_probe(){
    if test "$open_until" -eq 0; then sleep .22;return;fi
    remaining=$((open_until-$(clock_cs)))
    test "$remaining" -gt 0 || die 'health window timeout; use geometry-check'
    if test "$remaining" -gt 22;then remaining=22;fi
    sleep "$(printf '0.%02d' "$remaining")"
}
case "$op" in
 geometry)
   (set -C; echo "$tag" >"$t/geometry-opened") || die 'already opened, use geometry-check or geometry-fix'
   send "/bin/launchctl asuser @UID@ /usr/bin/sudo -u @LOGIN@ /usr/bin/open -a Safari 'http://127.0.0.1:18937/health'"
   open_until=$(($(clock_cs)+1000))
   log 'OPEN health'
   sleep 3;;
 geometry-check|geometry-fix|geometry-left|geometry-top|geometry-right|geometry-bottom)
   test -s "$t/geometry-opened" || die 'first call geometry';;
 *) exit 95;;
esac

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
        sleep .15
        for i in $(seq 1 5);do
            if ! (healthy); then
                if test "$(cat /sys/module/xnu/parameters/input_in)" = "$E/input"; then
                    ev '\001\000\020\001\000\000\000\000\000\000\000\000\000\000\000\000'
                fi
                exit 42
            fi
            move_to $((sx+(dx-sx)*i/5)) $((sy+(dy-sy)*i/5))
        done
        sleep .22
        ev '\001\000\020\001\000\000\000\000\000\000\000\000\000\000\000\000'
        sleep .55
    }


# Clear stale readiness before any observation or adjustment.
: > "$t/geometry-ready"
number=0
sample(){
    while :; do
        healthy
        check_open_time
        number=$((number+1))
        mark="G7E_$tag-$number"
        send "echo $mark \$(/bin/sh /private/var/tmp/$run/geometry)"
        receipt=
        for n in $(seq 1 45);do
            healthy
            check_open_time
            receipt=$(tail -n 1100 "$t/host-during.log" | awk -v key="darwin console: $mark " 'index($0,key){print substr($0,index($0,key)+length(key));exit}')
            if test -n "$receipt";then break;fi
            pause_probe
        done
        check_open_time
        test -n "$receipt" || die 'no new bounds receipt'
        log "OBSERVE $number $receipt"
        set -- $receipt
        test "$#" = 10 || die 'geometry shape'
        for field in "$@";do case "$field" in ''|*[!0-9]*) die 'invalid field';;esac;done
        if test "$open_until" -ne 0 && test "$3" = 0 && test "$4" = 0 && test ! -e "$t/geometry-window"; then
            log "WAIT_WINDOW $number"
            pause_probe
            continue
        fi
        break
    done
    open_until=0
    test "$1" -gt 1 && test "$1" = "$2" && test "$3" = 1 && test "$4" -gt 0 || die 'need a single visible front Safari window'
    pair="$1 $4"
    if test ! -e "$t/geometry-window"; then (set -C;echo "$pair" >"$t/geometry-window"); fi
    test "$(cat "$t/geometry-window")" = "$pair" || die 'Safari identity changed'
    left=$5; top=$6; width=$7; height=$8; dw=$9; shift 9; dh=$1
    right=$((left+width));bottom=$((top+height))
    test "$dw" = 1280 && test "$dh" = 800 && test "$width" -ge 500 && test "$height" -ge 250 &&
       test "$left" -ge 0 && test "$top" -ge 24 && test "$right" -le "$dw" && test "$bottom" -le "$dh" || die 'unexpected display or window extent'
    midx=$((left+width/2)); midy=$((top+height/2))
}
fit(){
    test "$left" -ge 80 && test "$left" -le 116 && test "$top" -ge 125 && test "$top" -le 142 &&
    test "$width" -ge 1010 && test "$width" -le 1090 && test "$height" -ge 568 && test "$height" -le 642 &&
    test "$bottom" -ge 709 && test "$bottom" -le 749 && test "$right" -ge 1129 && test "$right" -le 1160 &&
    test "$((top-45))" -ge 80 && test "$((dw-right))" -ge 80
}
adjust(){
    edge=$1
    case "$edge" in
      top)    pos=$top;    goal=130;  x0=$midx; y0=$((top+1));    x1=$midx; y1=$((goal+1));;
      left)   pos=$left;   goal=98;   x0=$((left+1)); y0=$midy;   x1=$((goal+1)); y1=$midy;;
      right)  pos=$right;  goal=1150; x0=$((right-1));y0=$midy;   x1=$((goal-1));y1=$midy;;
      bottom) pos=$bottom; goal=725;  x0=$midx;y0=$((bottom-1));  x1=$midx;y1=$((goal-1));;
      *) die 'bad edge';;
    esac
    delta=$((goal-pos))
    if test "$delta" -ge -4 && test "$delta" -le 4;then return;fi
    if test "$edge" = bottom && test "$bottom" -gt 751;then die 'avoid Dock interaction';fi
    if test "$edge" = top && test "$bottom" -lt 390;then die 'insufficient height';fi
    if test "$edge" = right && test "$left" -gt 638;then die 'insufficient width';fi
    before=$receipt
    log "DRAG $edge $x0 $y0 $x1 $y1"
    drag_edge "$x0" "$y0" "$x1" "$y1"
    sample
    if test "$before" = "$receipt";then log "UNCHANGED $edge";fi
}
sample
case "$op" in
 geometry|geometry-fix)
    if ! fit;then
        if test "$right" -lt 1129 || test "$right" -gt 1160;then adjust right;fi
        if test "$left" -lt 80 || test "$left" -gt 116;then adjust left;fi
        if test "$top" -lt 125 || test "$top" -gt 142;then adjust top;fi
        if test "$bottom" -lt 709 || test "$bottom" -gt 749;then adjust bottom;fi
    fi;;
 geometry-check) :;;
 *) adjust "${op#geometry-}";;
esac
healthy
last=$receipt
sleep .55
sample
healthy
screencap -p "$t/geometry-$tag.png"
test "$last" = "$receipt" || die 'window still moving; use geometry-check'
fit || die 'outside measured margins; use geometry-fix or a single edge command'
log "GEOMETRY_READY $receipt top_room=$((top-45)) right_room=$((dw-right))"

printf '%s %s\n' "$tag" "$pair" >"$t/geometry-ready"
