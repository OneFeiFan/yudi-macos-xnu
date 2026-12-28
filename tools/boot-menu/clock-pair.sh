#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Read just one guest timestamp during an already authorized REC session.
# Pass the reviewed clock-sample.sh path, its digest and a fresh sample tag.
set -eu
[ "$#" = 3 ] || exit 2
sample=$1; hash=$2; tag=$3
[ "$(sha256sum "$sample" | cut -d' ' -f1)" = "$hash" ] || exit 2
case "$tag" in ''|*[!a-zA-Z0-9]*) exit 2;; esac
[ "${#tag}" -le 20 ] || exit 2
r=/data/adb/yudi-macos
state=$r/.recovery-result
sid=$(sed -n 's/^session=//p' "$state")
sha=$(sed -n 's/^launcher_sha256=//p' "$state")
printf '%s\n' "$sha"|grep -Eq '^[a-f0-9]{64}$' || exit 2
rev=kit-$(printf %.16s "$sha")
kit=$r/releases/$rev
disk=$(cat "$kit/WORK-DISK")
stream="$disk.yudi/console"
case "$disk" in /data/local/tmp/yudi-kit-*/work.img) ;; *) exit 2;; esac
[ "$(readlink -f "$stream")" = "$stream" ] && [ -f "$stream" ] &&
    [ "$(stat -c '%u:%g:%a:%h' "$stream")" = 0:0:600:1 ] || exit 2
check() {
    [ "$(getprop ro.product.device)" = yudi ] &&
        [ "$(getprop init.svc.recovery)" = running ] &&
        [ "$(getprop twrp.user.0.decrypt)" = 1 ] &&
        [ "$(cat /sys/module/firmware_class/parameters/path)" = "$kit/firmware" ] &&
        [ "$(cat /sys/module/xnu/parameters/console_in)" = "$stream" ] &&
        [ "$(cat /sys/module/xnu/parameters/disk)" = "$disk" ] &&
        [ ! -e /tmp/yudi-recovery-live/stop ] &&
        printf 'revision=%s\nlauncher_sha256=%s\n' "$rev" "$sha" | cmp -s - "$r/active.conf" &&
        printf 'format=YUDI_REC1\nlauncher_sha256=%s\nsession=%s\nstep=monitor\nstatus=presented\nreason=none\n' "$sha" "$sid" | cmp -s - "$state"
}
check
marker="darwin console: YUDI_CLOCK1 guest $tag "
if dmesg | grep -Fq "$marker"; then exit 2; fi
a=$(sh "$sample" host "$tag")
# The kernel log file can lag by seconds. Poll the read-only ring. Entries
# echoed by the shell do not match the anchored numeric response.
printf '\necho YUDI_CLOCK1 guest %s $(/bin/date "+%%s %%z")\n' "$tag" >> "$stream"
for i in $(seq 1 15); do
    g=$(dmesg | awk -v key="$marker" '$0 ~ /fki: darwin console:/ && index($0,key) {
        v=substr($0,index($0,key)+length(key)); if(v~/^[0-9]+ [+-][0-9][0-9][0-9][0-9]$/)print v
    }')
    [ -n "$g" ] && break
    sleep .08
done
b=$(sh "$sample" host "$tag")
check
[ -n "$g" ] && [ "$(printf '%s\n' "$g" |wc -l)" -eq 1 ] || exit 2
printf '%s\nYUDI_CLOCK1 guest %s %s\n%s\n' "$a" "$tag" "$g" "$b"
