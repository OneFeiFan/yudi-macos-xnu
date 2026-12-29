#!/system/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# Transfer only the known two-file probe to a live, operator-selected REC session.
# No restart, trust changes, system bundle installation, or network required.
set -eu
umask 077
cd "$(dirname "$0")"
test "$#" = 3 || { echo 'usage: sh rec-probe.sh LAUNCHER_SHA SESSION PROBE_TGZ_SHA'; exit 2; }
sha=$1; sid=$2; hash=$3
for h in "$sha" "$hash"; do
    test "${#h}" = 64
    case "$h" in *[!a-f0-9]*) exit 2;; esac
done
owner=${sid##*-}
case "$owner" in ''|*[!0-9]*) exit 2;; esac
test "$(cat /proc/sys/kernel/random/boot_id)-$owner" = "$sid"
test "$(sha256sum probe.tgz | cut -d ' ' -f1)" = "$hash"
test "$(tar -tzf probe.tgz)" = "$(printf 'metal-surface\nred.air\nSHA256SUMS\n')"
r=/data/adb/yudi-macos
rev=kit-$(printf %.16s "$sha")
kit=$r/releases/$rev
test "$(sha256sum "$kit/start.sh"|cut -d' ' -f1)" = "$sha"
disk=$(cat "$kit/WORK-DISK")
case "$disk" in /data/local/tmp/yudi-kit-*/work.img) ;; *) exit 2;; esac
stream=$disk.yudi/console
test "$(readlink -f "$stream")" = "$stream"
test "$(stat -c '%u:%g:%a:%h' "$stream")" = 0:0:600:1
live() {
    test "$(cat /sys/module/xnu/parameters/console_in)" = "$stream" &&
    test "$(cat /sys/module/xnu/parameters/disk)" = "$disk" &&
    test "$(cat /sys/module/firmware_class/parameters/path)" = "$kit/firmware" &&
    test ! -e /tmp/yudi-recovery-live/stop &&
    printf 'revision=%s\nlauncher_sha256=%s\n' "$rev" "$sha" | cmp -s - "$r/active.conf" &&
    printf 'format=YUDI_REC1\nlauncher_sha256=%s\nsession=%s\nstep=monitor\nstatus=presented\nreason=none\n' "$sha" "$sid" | cmp -s - "$r/.recovery-result"
}
test "$(getprop init.svc.recovery)" = running
test "$(getprop twrp.user.0.decrypt)" = 1
live
test "$(cat "$disk.yudi/visible-ab/zero-diag-recovery-$sid.host.pid")" -gt 1
token=YT$(tr -d '-' </proc/sys/kernel/random/uuid | cut -c1-12)
root=/private/var/tmp/$token
echo "PROBE_BEGIN $token $sid"
feed() { printf '%s\n' "$1" >>"$stream"; }
seen() { dmesg | grep -aF "darwin console: ${token}_$1" | tail -1; }
ack() {
    for delay in .04 .08 .16 .3 .6 1 1 1 2 2; do
        sleep "$delay"
        got=$(seen "$1")
        if [ -n "$got" ]; then return 0; fi
    done
    echo "NO_RECEIPT $token $1" >&2; return 1
}
encoded=$(mktemp ./encoded-XXXXXX)
restore=0
cleanup() {
    rm -f "$encoded"
    if [ "$restore" = 1 ] && live; then feed 'test -z "$tu_stty" || /bin/stty "$tu_stty"'; fi
}
trap cleanup EXIT
trap 'exit 2' INT TERM HUP
base64 -w 720 probe.tgz > "$encoded"
restore=1
feed ""
feed "tu_dir=$root; tu_stty=\$(/bin/stty -g) && /bin/mkdir -m 700 $root && /bin/stty -echo && echo ${token}_READY"
ack READY
i=0
while IFS= read -r data || [ -n "$data" ]; do
    case "$data" in ''|*[!a-zA-Z0-9+/=]*) exit 2;; esac
    test "${#data}" -le 720
    if [ $((i%16)) = 0 ]; then live; fi
    i=$((i+1))
    feed "echo '$data' >>$root/b64 && echo ${token}_X${i}Z"
    ack "X${i}Z"
    if [ $((i%64)) = 0 ]; then echo "ACK $i"; fi
done < "$encoded"
live
feed '/bin/stty "$tu_stty"'
restore=0
feed "(cd $root && /usr/bin/base64 -D -i b64 -o probe.tgz && echo '$hash  probe.tgz' | /usr/bin/shasum -a 256 -c - && /usr/bin/tar -xzf probe.tgz && /usr/bin/shasum -a 256 -c SHA256SUMS && /usr/bin/codesign --verify --strict metal-surface) >$root/verify.log 2>&1 && echo ${token}_VERIFIED || echo ${token}_BAD"
for i in $(seq 1 30); do
    if [ -n "$(seen VERIFIED)" ]; then echo "VERIFIED $token"; break; fi
    if [ -n "$(seen BAD)" ]; then
        feed "/usr/bin/tail -6 $root/verify.log | /usr/bin/sed 's/^/${token}_VERIFY /'"
        sleep 1; dmesg | grep -aF "darwin console: ${token}_VERIFY " | tail -6
        exit 3
    fi
    sleep 1
done
test -n "$(seen VERIFIED)"
live
feed "(cd $root && YUDI_SURFACE_CLAIM=1 YUDI_SURFACE_METALLIB=$root/red.air $root/metal-surface --linked) >$root/result 2>&1; echo ${token}_EXIT\$?"
for i in $(seq 1 90); do
    result=$(seen EXIT)
    if [ -n "$result" ]; then break; fi
    sleep 1
done
test -n "$result" || { echo "NO_RESULT $token"; exit 4; }
echo "$result"
live
feed "/usr/bin/grep '^metal-surface ' $root/result | /usr/bin/tail -20 | /usr/bin/sed 's/^/${token}_LINE /'; echo ${token}_END"
ack END
lines=$(dmesg | grep -aF "darwin console: ${token}_LINE " | tail -20)
echo "$lines"
case "$result" in *"_EXIT0") ;; *) exit 5;; esac
test "$(echo "$lines"|grep -c 'metal-surface claimed frame=')" = 2
echo "$lines" | grep -Fq 'metal-surface PASS frames=2 processes=2 gpu_reader=1'
echo "PROBE_PASS $token"
