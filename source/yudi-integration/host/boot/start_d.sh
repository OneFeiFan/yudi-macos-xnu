#!/system/bin/sh
# start the chroot gpu daemon with the real xnu-hostcall minor
MIN=$(awk '$2=="xnu-hostcall"{print $1}' /proc/misc)
if [ -z "$MIN" ]; then
  echo NO_HOSTCALL_MINOR
  exit 1
fi
echo "hostcall minor: $MIN"
exec /data/local/chroots/debian-arm64/enter-anlan-ns /bin/sh /root/p1/start_daemon2.sh 10 "$MIN"
