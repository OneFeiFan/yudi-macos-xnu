#!/system/bin/sh
D=/data/local/tmp/xnu
setsid sh $D/xnu6g.sh start </dev/null >$D/start.out 2>&1 &
sleep 8
setsid sh $D/start_d.sh </dev/null >$D/daemon.out 2>&1 &
sleep 3
sh $D/xnu.sh ui
echo STACK_STARTED
