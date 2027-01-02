# SPDX-License-Identifier: MIT
blank 16777216
dd if=/mnt/stick of=/stick bs=1M 2>/dev/null
BOOTARGS=xnuusb=1 load_macos rec_usb=1
until_seen 200 "BENCH: ready"
# A stick at the simulated port, as Linux sees one.
mount -t configfs none /sys/kernel/config; cd /sys/kernel/config/usb_gadget; mkdir g; cd g
echo 0x1209 > idVendor; echo 0x5806 > idProduct; mkdir strings/0x409; echo bench > strings/0x409/manufacturer; echo Stick > strings/0x409/product; echo 0123456789AB > strings/0x409/serialnumber
mkdir configs/c.1 functions/mass_storage.0; echo 1 > functions/mass_storage.0/lun.0/removable; echo /stick > functions/mass_storage.0/lun.0/file; ln -s functions/mass_storage.0 configs/c.1/; ls /sys/class/udc > UDC; cd /
i=0; while [ ! -e /sys/bus/usb/devices/1-1/devnum ] && [ $i -lt 100 ]; do /bin/busybox usleep 100000; i=$((i+1)); done
echo "BENCH-HOST $(cat /sys/bus/usb/devices/1-1/product) at $(cat /sys/bus/usb/devices/1-1/speed) Mbit/s"
/mnt/xnu-usb 1-1 /dev/xnu-usb & dev=$!
until_seen 120 "BENCH: pull it"; kill $dev; wait $dev
until_ended 60
cmp -s /stick /mnt/stick && echo "BENCH: FAIL nothing was written" || echo "BENCH: ok   the stick was written"
[ "$(dd if=/stick bs=512 skip=40000 count=1 2>/dev/null | head -c 14)" = "written by mac" ] && echo "BENCH: ok   at the right place" || echo "BENCH: FAIL at the right place"
rmmod xnu && echo "BENCH: ok   the module unloads" || echo "BENCH: FAIL the module stays"
