#!/bin/sh
# The REC side and an access point, as tests/rec_wifi_vm/inside.py has them. In the chroot, before macOS starts.
export PATH=/system/bin:/usr/sbin:/usr/bin:/sbin:/bin
B=/bench/rec
mkdir -p /system/bin /system/etc /tmp/ap /tmp/www /run; cp -a /etc/. /system/etc/; mv /etc /etc.old; ln -s /system/etc /etc
cp /bin/mksh /system/bin/sh
printf '#!/bin/sh\ncase "$1" in ro.product.device) echo yudi ;; init.svc.recovery) echo running ;; esac\n' > /system/bin/getprop; chmod 755 /system/bin/getprop
ip link set lo up
cat > /tmp/ap/hostapd <<C
interface=wlan1
driver=nl80211
hw_mode=g
channel=6
ctrl_interface=/tmp/ap/ctl
bssid=02:00:00:00:01:00
bridge=br0
ssid=BenchOpen
bss=v1
bssid=02:00:00:00:01:01
bridge=br0
ssid=BenchTwo
ctrl_interface=/tmp/ap/ctl
bss=v2
bssid=02:00:00:00:01:02
bridge=br0
ssid=BenchWpa
ctrl_interface=/tmp/ap/ctl
wpa=2
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
wpa_passphrase=benchsecret
bss=v3
bssid=02:00:00:00:01:03
bridge=br0
ssid=BenchSae
ctrl_interface=/tmp/ap/ctl
wpa=2
wpa_key_mgmt=SAE
ieee80211w=2
sae_require_mfp=1
rsn_pairwise=CCMP
sae_password=benchsecret
C
printf 'start 10.9.0.20\nend 10.9.0.90\ninterface br0\nlease_file /tmp/ap/leases\npidfile /tmp/ap/pid\nmin_lease 10\noption lease 3600\noption subnet 255.255.255.0\noption router 10.9.0.1\noption dns 10.9.0.1\n' > /tmp/ap/dhcp; touch /tmp/ap/leases; echo 'from the internet' > /tmp/www/hello
unshare -n sh -c 'echo $$ > /tmp/ap/ns; while [ ! -e /tmp/ap/go ]; do sleep 0.1; done; ip link set lo up; ip link add br0 type bridge; ip addr add 10.9.0.1/24 dev br0; ip link set br0 up; busybox httpd -p 10.9.0.1:8000 -h /tmp/www; busybox udhcpd /tmp/ap/dhcp; exec hostapd /tmp/ap/hostapd > /tmp/ap/log 2>&1' &
while [ ! -s /tmp/ap/ns ]; do sleep 0.1; done
iw phy phy1 set netns $(cat /tmp/ap/ns) && touch /tmp/ap/go
W=/tmp/yudi-wifi; mkdir -m 700 $W; mkdir -m 700 $W/run
for f in link.sh lease.sh guest.sh xnu-net real_cli; do cp $B/$f $W/run/; done; cp $B/wpa_supplicant $W/run/real_wpa; cp /usr/bin/busybox $W/run/busybox; touch $W/run/wpa_cli $W/run/wpa_supplicant
cat > $W/run/ld-linux-aarch64.so.1 <<'C'
#!/bin/sh
d=$2; shift 2; prog=$1; shift
case "$prog" in
    */wpa_cli) exec $d/real_cli "$@" ;;
    */xnu-net) exec $d/xnu-net "$@" ;;
    */wpa_supplicant)
        for a do shift; [ "$a" = -B ] || set -- "$@" "$a"; done
        $d/real_wpa "$@" -d -t >/tmp/wpa.debug 2>&1 </dev/null &
        sleep 3; exit 0 ;;
esac
exit 9
C
chmod 700 $W/run/*
echo "BENCH-REC world ready"
