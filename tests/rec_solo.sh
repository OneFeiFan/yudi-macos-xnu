# SPDX-License-Identifier: MIT
# usage: rec_solo.sh FOLDER SCENARIO, in a mount namespace of its own. Real
# control groups, and an init that ends a service the way Android does.
S=$1; T=/tmp/solo; rm -rf $T; mkdir -p $T/bin $T/props
T0=$(mktemp -d); mount -t cgroup2 none $T0
CG=$T0/uid_0/fox_$2; mkdir -p $CG
cat > $T/bin/getprop <<'X'
#!/bin/sh
cat /tmp/solo/props/$1 2>/dev/null
X
# Init: a stopped service loses its whole control group and process group.
cat > $T/bin/setprop <<'X'
#!/bin/sh
echo "$1 $2" >> /tmp/solo/setprop.log
if [ "$1" = sys.usb.config ]; then
    echo "$2" > /tmp/solo/props/sys.usb.config
    echo "$2" > /tmp/solo/props/sys.usb.state
    case "$2" in
        none) echo 0 > /tmp/solo/props/sys.usb.ffs.ready ;;
        adb) echo 1 > /tmp/solo/props/sys.usb.ffs.ready; echo a600000.dwc3 > /tmp/solo/udc ;;
    esac
    exit 0
fi
CG=$(cat /tmp/solo/cg); fox=$(cat /tmp/solo/fox)
if [ "$1 $2" = "ctl.stop recovery" ]; then
    for p in $(cat $CG/cgroup.procs); do kill -9 $p; done; kill -9 -$fox 2>/dev/null
fi
case "$1" in ctl.stop) echo stopped ;; ctl.start) echo running ;; esac > "/tmp/solo/props/init.svc.$2"
X
printf '#!/bin/sh\necho reboot >> /tmp/solo/setprop.log\n' > $T/bin/reboot; printf '#!/bin/sh\ncat /tmp/solo/fox\n' > $T/bin/pidof
chmod 755 $T/bin/*; export PATH=$T/bin:$PATH; for s in recovery vendor.keymint-qti gatekeeper-1-0 vendor.qseecomd; do echo running > $T/props/init.svc.$s; done; echo $CG > $T/cg
echo on > $T/solo
sed -n '/^# BEGIN SESSION/,/^# END SESSION/p; /^# BEGIN SOLO/,/^# END SOLO/p' $S/yudi-recovery.sh > $T/solo.inc
if [ "$2" = usb ]; then
    echo 1 > $T/props/sys.usb.configfs
    echo 1 > $T/props/sys.usb.ffs.ready
    echo mtp,adb > $T/props/sys.usb.config
    echo mtp,adb > $T/props/sys.usb.state
    echo running > $T/props/init.svc.adbd
    echo a600000.dwc3 > $T/props/sys.usb.controller
    echo device > $T/role
    sed -i "s|/sys/class/usb_role/a600000.ssusb-role-switch/role|$T/role|g; s|/config/usb_gadget/g1/UDC|$T/udc|g" $T/solo.inc
fi
cat > $T/session <<X
r=/data/adb/yudi-native; base=$T/base; solo=0; retired=0; guard=; stopped=
action=run; solo_switch=$T/solo
. $T/solo.inc
echo START; [ "$2" = held ] && { sleep 300 & }
if solo_leave; then echo LEFT; else echo NOTLEFT; fi
sleep 301 & echo \$! > $T/desktop
sh -c 'sleep 302 & wait' & echo \$! > $T/nested
[ "$2" = straggler ] && echo \$(cat $T/desktop) > $CG/cgroup.procs
sleep 1
if solo_retire; then echo RETIRED; else echo KEPT; fi
echo "ALIVE \$(kill -0 \$(cat $T/desktop) 2>/dev/null && echo desktop) \$(kill -0 \$(cat $T/nested) 2>/dev/null && echo nested)"
[ "$2" = lost ] && kill -9 \$\$
solo_finish \$([ "$2" = fault ] && echo 1 || echo 0)
echo FINISHED
X
# The tablet also reports the recovery child in pidof. Init identifies
# which PID owns the service, and the child shares its process group.
if [ "$2" = normal ]; then
    cat > "$T/bin/pidof" <<'X'
#!/bin/sh
echo "$(cat /tmp/solo/mtp) $(cat /tmp/solo/fox)"
X
fi
# OrangeFox: in its group, holding memory, with file transfer and our session as children
cat > $T/foxmain <<X
echo \$\$ > $CG/cgroup.procs; echo \$\$ > $T/fox
( exec sleep 303 ) & echo \$! > $T/mtp
cat $T/fox > $T/props/init.svc_debug_pid.recovery
${SH_:-mksh} $T/session 2>&1 | while read -r l; do echo "GUI \$l"; done > $T/gui &
wait
X
setsid sh $T/foxmain > /dev/null 2>&1 & sleep ${WAIT_:-9}
echo "== $2"; cat $T/gui | tr '\n' ' '; echo; [ -f $T/base.solo.log ] && sed 's/^/log: /' $T/base.solo.log
echo "setprop: $(tr '\n' ',' < $T/setprop.log 2>/dev/null)"; for n in fox mtp desktop; do kill -0 $(cat $T/$n) 2>/dev/null && echo -n "$n alive; " || echo -n "$n gone; "; done; echo
for p in $(cat $CG/cgroup.procs) $(cat $T/desktop $T/nested $T/mtp); do kill -9 $p 2>/dev/null; done; pkill -f 'sleep 30[0-9]' 2>/dev/null; true
