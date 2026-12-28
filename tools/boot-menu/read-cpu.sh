#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Two read-only samples. Feed to adb exec-out sh -s, no guest or trace access.
set -eu
fail() { echo "REC_CPU_INCOMPLETE reason=$1" >&2; exit 2; }
number() { case "$1" in ''|0*|*[!0-9]*) return 1 ;; esac; }
has_arg() { tr '\000' '\n' < "$proc/$1/cmdline" | grep -Fxq -- "$2"; }
# Same session identity as frames.sh. insmod stays inside the boot vCPU.
worker() {
    id=$(cat "$base.$1.pid") && number "$id" &&
    born=$(cat "$base.$1.starttime") && number "$born" &&
    [ "$(awk '{sub(/^[0-9]+ [(].*[)] /,"");print $20}' "$proc/$id/stat")" = "$born" ] &&
    has_arg "$id" "$release/$2"
}
sample() (
    root=$1
    proc=$root/proc
    params=$root/sys/module/xnu/parameters
    boot=$(cat "$proc/sys/kernel/random/boot_id") || fail boot
    case "$boot" in ''|*[!0-9a-f-]*) fail boot ;; esac
    disk=$(cat "$params/disk") || fail xnu-not-active
    case "$disk" in /data/*) ;; *) fail disk ;; esac
    fw=$(cat "$root/sys/module/firmware_class/parameters/path") || fail firmware
    release=${fw%/firmware}
    case "$fw" in /data/adb/yudi-macos/releases/kit-*/firmware) ;; *) fail firmware ;; esac
    chosen=
    for entry in "$root$disk.yudi/visible-ab/zero-diag-recovery-$boot-"*.insmod.pid; do
        [ -f "$entry" ] || continue
        base=${entry%.insmod.pid}
        [ "$(cat "$base.boot-id" 2>/dev/null)" = "$boot" ] || continue
        worker insmod modules/xnu.ko 2>/dev/null || continue
        [ -z "$chosen" ] || fail ambiguous-session
        chosen=$base
        launch=$id
    done
    [ -n "$chosen" ] || fail no-live-recovery-session
    base=$chosen
    worker host bin/xm2v-hostcall || fail host-identity
    host=$id
    worker bridge bin/display-bridge || fail bridge-identity
    bridge=$id
    native=$(cat "$root/tmp/yudi-recovery-live/native.pid") && number "$native" &&
        has_arg "$native" /system/bin/yudi-native-display &&
        has_arg "$native" /tmp/yudi-recovery-live/display.sock || fail native-identity

    # Match the secondary kthreads, and only renderers spawned by
    # this hostcall endpoint. A glibc loader name alone is not an identity.
    peers=$(awk -v owner="$host" 'BEGIN {
        for (i=1; i<ARGC; i++) {
            f=ARGV[i]; if ((getline line < f)>0) {
                pid=line+0; name=line; sub(/^[0-9]+ [(]/,"",name); sub(/[)] [^ ].*$/,"",name)
                sub(/^[0-9]+ [(].*[)] /,"",line); split(line,v," ")
                if (v[2]==2 && name=="xnu-cpu") print "secondary:"pid
                if (v[2]==2 && (name=="xnu-monitor" || name=="xnu-fb")) print name":"pid
                if (v[2]==owner) print "renderer:"pid
            }
            close(f)
        }
        exit
    }' "$proc"/[0-9]*/stat) || fail discovery
    set --
    for peer in "boot:$launch" "host:$host" "bridge:$bridge" "native:$native" $peers; do
        pid=${peer#*:}
        if [ "${peer%:*}" = renderer ]; then
            tr '\000' '\n' < "$proc/$pid/cmdline" |
                awk -v binary="$release/bin/xm2v-hostcall" -v owner="$host" '
                    prev=="--renderer" && $0==owner {child=1}
                    $0==binary {path=1}
                    {prev=$0}
                    END {exit !(child && path)}' || continue
        fi
        for td in "$proc/$pid/task/"[0-9]*; do
            [ -d "$td" ] || continue
            set -- "$@" "$peer:${td##*/}"
        done
    done
    awk -v root="$root" -v session="${base##*/}" '
    function read1(f,   v,ok) { ok=getline v < f; close(f); return ok>0?v:"NA" }
    BEGIN {
        p=root"/proc/"; x=root"/sys/module/xnu/parameters/"
        split(read1(p"uptime"),up," ")
        print "session",session,up[1],read1(x"cpus"),read1(x"cpu_first"),read1(x"park_secondaries"),read1(root"/sys/devices/system/cpu/online"),read1(p"sys/kernel/sched_schedstats")
        for (i=1; i<ARGC; i++) {
            split(ARGV[i],t,":"); f=p t[2]"/task/"t[3]"/"
            line=read1(f"stat"); if (line=="NA") continue
            sub(/^[0-9]+ [(].*[)] /,"",line)
            if (split(line,v," ")<37 || v[1]=="Z" || v[1]=="X") continue
            file=f"status"; mask="NA"
            while ((getline line < file)>0) if (line ~ /^Cpus_allowed_list:/) {
                split(line,a," "); mask=a[2]; break
            }
            close(file)
            if (mask !~ /^[0-9,-]+$/) mask="NA"
            if (split(read1(f"schedstat"),s," ")!=3 || s[1]!~/^[0-9]+$/ ||
                s[2]!~/^[0-9]+$/ || s[3]!~/^[1-9][0-9]*$/) s[1]=s[2]=s[3]="NA"
            print "task", t[1],t[2],t[3],v[20],mask,v[37],v[12]+v[13],s[1],s[2],s[3]
        }
        exit
    }' "$@"
)

case "$#:${1:-}" in
    3:--fixture) one=$2; two=$3; delay=0 ;;
    0:|1:[1-5])
        [ "$(getprop ro.product.device)" = yudi ] && [ "$(getprop init.svc.recovery)" = running ] || fail recovery
        one=; two=; delay=${1:-1} ;;
    *) fail usage ;;
esac
first=$(sample "$one") || exit 2
if [ "$delay" != 0 ]; then sleep "$delay"; fi
second=$(sample "$two") || exit 2
printf '%s\n%s\n' "$first" "$second" | awk '
function intersects(mask,   n,j,v,k) {
    if (mask=="NA") return "NA"
    n=split(mask,k,",")
    for(j=1;j<=n;j++) {
        split(k[j],v,"-")
        if (v[1]+0<=7 && (v[2]!=""?v[2]:v[1])+0>=firstcpu) return "yes"
    }
    return "no"
}
function diff(x,y) {return (x=="NA" || y=="NA" || x<y)?"NA":sprintf("%.0f",x-y)}
$1=="session" {
    snap++
    print "REC_CPU_SAMPLE n="snap,"uptime="$3,"cpus="$4,"cpu_first="$5,"park="$6,"online="$7,"schedstats="$8
    if(snap==1) {session=$2; start=$3; cpus=$4; firstcpu=$5}
    if($2!=session || $3!~/^[0-9]+[.][0-9]+$/ || (snap==2 && $3<=start)) bad=1
    if($4!=cpus || $5!=firstcpu || $6!=0 || $7!="0-7" ||
       !(($4==4 && $5==4) || ($4==8 && $5==0))) bad=1
    if($8!=1) no_wait=1
    next
}
$1=="task" {
    role=$2; pid=$3; tid=$4; id=role":"pid":"tid":"$5; main=(pid==tid)
    guest=(role=="boot" || role=="secondary")
    fixed=guest || role=="host" || role=="bridge" || role=="native"
    if(main && fixed) {
        required[snap]++
        if(role=="boot" && $6!=firstcpu) bad=1
        if(role=="secondary" && $6+0<=firstcpu) bad=1
        if(guest && ($6!~/^[0-7]$/ || $6!=$7 || seen[snap,$6]++)) bad=1
        if($6=="NA") bad=1
    }
    if(snap==1) {
        before[id]=$6; last[id]=$7; ticks[id]=$8; run[id]=$9; wait[id]=$10; slices[id]=$11
        next
    }
    if(!(id in before)) { new_tasks++; if(main && fixed) bad=1; next }
    after[id]=1
    if(guest && main && $6!=before[id]) bad=1
    if(role=="renderer" && main) renderers++
    dt=diff($8,ticks[id]); dr=diff($9,run[id]); dw=no_wait?"NA":diff($10,wait[id]); ds=diff($11,slices[id])
    if(guest && main && (dt+0>0 || dr+0>0)) progressed++
    if (main || dt+0>0 || dr+0>0 || dw+0>0 || $6!=before[id]) {
        print "REC_CPU_TASK role="role,"pid="pid,"tid="tid,"main="main,"allowed="before[id]"->"$6,"overlap="intersects($6),"last_cpu="last[id]"->"$7,"ticks="dt,"run_ns="dr,"wait_ns="dw,"slices="ds
    }
}
END {
    if(snap!=2 || required[1]!=cpus+3 || required[2]!=cpus+3) bad=1
    if(!bad) for(c=firstcpu;c<=7;c++) {
        if(!seen[1,c] || !seen[2,c]) bad=1
        if(c!=firstcpu) binding=binding ","
        binding=binding c
    }
    for(id in before) if(!(id in after)) gone++
    print "REC_CPU_RESULT binding="(bad?"unconfirmed":binding),"renderers="renderers+0,"new_tasks="new_tasks+0,"gone_tasks="gone+0,"fixed="required[1]+0"->"required[2]+0,"progressed="progressed+0
    if(bad) exit 2
}'
