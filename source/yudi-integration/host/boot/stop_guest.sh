#!/system/bin/sh
echo 1 > /sys/module/xnu/parameters/stop_run 2>/dev/null
for i in $(seq 1 60); do pidof insmod >/dev/null || break; sleep 1; done
echo "insmod=$(pidof insmod)"
rmmod xnu 2>&1
echo "rmmod_rc=$?"
if lsmod | grep -q '^xnu'; then echo XNU_STILL_LOADED; else echo XNU_GONE; fi
