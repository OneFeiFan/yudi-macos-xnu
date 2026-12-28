# Invoked inside each of the two existing session snapshots.
function irq_sample(p,   f,s,n,i,key,kind,err,ok,row,t,a,v,psi) {
    f=p"interrupts"
    ok=((getline s < f)>0 && split(s,a," ")==8)
    for(i=1;i<=8;i++) if(a[i]!="CPU"(i-1)) ok=0
    err="NA"
    while((getline s < f)>0) {
        if (s ~ /^[ \t]*$/) continue
        key=s; sub(/:.*/,"",key); sub(/^[ \t]*/,"",key)
        sub(/^[^:]*:/,"",s)
        n=split(s,a," ")
        if(key=="Err") {
            if(err!="NA" || n!=1 || a[1]!~/^[0-9]+$/) ok=0
            err=a[1]; continue
        }
        if(n<8 || key!~/^(IPI)?[0-9]+$/ || err!="NA") {ok=0;continue}
        kind=(key~/^IPI/?"ipi":"numbered")
        if(kind=="numbered" && s ~ /[ \t]arch_timer([ \t,]|$)/) kind="timer"
        # Do not emit IRQ names, paths or unparsed procfs content.
        row=""
        for(i=1;i<=8;i++) {
            if(a[i]!~/^[0-9]+$/) {ok=0;break}
            row=row" "a[i]
        }
        if(i==9) print "irq",key,kind,row
    }
    close(f)
    psi="NA"
    t=read1(p"pressure/cpu")
    if(t ~ /^some .* total=[0-9]+$/) {sub(/^.* total=/,"",t);psi=t}
    print "edge",ok,err,psi
}
# -- deltas --
$1=="session" {endtime=$3}
$1=="irq" {
    id=$2
    if(NF!=11 || seenirq[snap,id]++) broken=1
    if(snap==1) {
        kind[id]=$3
        for(i=0;i<8;i++) prev[id,i]=$(i+4)
        next
    }
    if(!(id in kind) || kind[id]!=$3) {broken=1;next}
    for(i=0;i<8;i++) {
        d=diff($(i+4),prev[id,i])
        if(d=="NA") broken=1
        sums[$3,i]+=d
        if(id=="IPI0") resched[i]=d
        if(id=="IPI1") callipi[i]=d
    }
    next
}
$1=="edge" {
    if(++edges!=snap || $2!=1 || $3=="NA") broken=1
    errors[snap]=$3; psi[snap]=$4
    next
}
function irq_report(   i,k,err,coverage,excess,dt,cpu_some) {
    err=diff(errors[2],errors[1])
    cpu_some=diff(psi[2],psi[1])
    for(k in kind) if(!seenirq[2,k]) broken=1
    if(edges!=2 || !("IPI0" in kind) || !("IPI1" in kind) ||
       !(("timer",0) in sums) || !(("numbered",0) in sums) || err=="NA") broken=1
    if(bad || edge1!~/^[0-9]+[.][0-9]+$/ || edge2!~/^[0-9]+[.][0-9]+$/ ||
       edge1<start || edge2<edge1 || edge2>endtime) {
        print "REC_CPU_PAIR state=incomplete reason=session-or-clock"
        return 0
    }
    dt=sprintf("%.0f",1000*(endtime-start))
    excess=(delay>0?sprintf("%.0f",1000*(edge2-edge1-delay)):"NA")
    print "REC_CPU_PAIR state="(broken?"incomplete":"paired"),"interval_ms="dt,"delay_s="delay,"observer_excess_ms="excess,"cpu_some_us="cpu_some,"irq_errors="(broken?"NA":err)
    if(broken) return 0
    for(i=0;i<8;i++) printf "REC_CPU_IRQ cpu=%d other_numbered=%.0f arch_timer=%.0f ipi=%.0f resched=%.0f calls=%.0f\n",i,sums["numbered",i],sums["timer",i],sums["ipi",i],resched[i],callipi[i]
    return 1
}
