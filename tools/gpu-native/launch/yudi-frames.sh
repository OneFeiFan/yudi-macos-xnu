#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Sourced at the end of the Android launcher or in the recovery monitor.
# Caller already verified the active release, disk, boot, tag and base.
# A successful launcher only means that it forked the bridge. Bind the evidence
# to this boot, this release and the workers that the launcher actually started.
# A worker can exit between stat and cmdline. Bound the procfs read:
# REC toybox tr can spin on an inherited dead process descriptor.
worker() {
    pid=$(cat "$base.$1.pid") || return 1
    case "$pid" in ''|0*|*[!0-9]*) return 1 ;; esac
    born=$(cat "$base.$1.starttime") || return 1
    case "$born" in ''|*[!0-9]*) return 1 ;; esac
    [ "$(awk '{sub(/^[0-9]+ [(].*[)] /,"");print $20}' "/proc/$pid/stat")" = "$born" ] &&
        dd if="/proc/$pid/cmdline" bs=16384 count=1 2>/dev/null | tr '\000' '\n' | grep -Fxq "$release/$2"
}
live() {
    [ ! -e "$base.trace-fault" ] && [ ! -e "$base.exit-trigger" ] &&
        [ "$(cat /sys/module/xnu/parameters/disk)" = "$disk" ] &&
        [ "$(cat /sys/module/firmware_class/parameters/path)" = "$release/firmware" ] &&
        worker insmod modules/xnu.ko && worker host bin/yudi-gpu &&
        [ "$(readlink -f "/proc/$pid/exe")" = "$release/bin/yudi-gpu" ] &&
        [ -d /sys/module/yudi_gpu ] && [ -c /dev/yudi-gpu ] &&
        worker bridge bin/display-bridge
}
verify_frames() {
    step=identity
    [ "$(cat "$base.boot-id")" = "$boot" ]
    grep -Fq 'event=launcher_ready' "$base.launcher.status"
    # No guest attachment exists until xnu.ko is running.
    for n in $(seq 1 300); do
        live || exit 1
        if grep -Eq '^yudi-gpu: chip 07030002, 192 GiB at 0x1000000000,' "$base.host.log"; then break; fi
        sleep .1
    done
    grep -Eq '^yudi-gpu: chip 07030002, 192 GiB at 0x1000000000,' "$base.host.log" || exit 1
    live || exit 1
    step=frames
    # Same 120-second window as installer status. No synthetic input, reboot or retry.
    for tick in $(seq 1 60); do
        if [ -s "$base.frames.csv" ] && [ -s "$base.bridge.log" ]; then
            # The bridge flushes the CSV every five seconds. Its status line can
            # precede the flush, so wait for the named frame rather than assuming
            # two independent tail calls observed the same instant.
            serial=$(tail -n 1 "$base.bridge.log" | awk '
                $1=="source=shared" && $2=="snapshot=0" {
                    for(i=3;i<=NF;i++) {
                        if ($i=="host_uploads=0") clean=1
                        if ($i~/^gpu_blits=[1-9][0-9]*$/) blits=substr($i,11)
                        if ($i~/^sync_fd_sent=[1-9][0-9]*$/) fences=substr($i,14)
                        if ($i~/^presented=[1-9][0-9]*$/) serial=substr($i,11)
                    }
                    if (clean && serial && blits && blits==fences) print serial
                }')
            if [ -n "$serial" ] && sent=$(tail -n 512 "$base.frames.csv" | awk -F, -v target="$serial" '
                /^[0-9]+,[1-9][0-9]*,shared,1,0$/ {
                    if ($2==target && earlier && $1>when && $2!=earlier) good=$1
                    when=$1; earlier=$2
                }
                END {if (!good) exit 1; print good}'); then
                live || exit 1
                step=shared
                printf 'YUDI_SHARED_FRAME session=%s serial=%s boottime_ns=%s\n' "$tag" "$serial" "$sent"
                exit 0
            fi
        fi
        sleep 2
        live || exit 1
    done
    printf 'YUDI_FOX_NO_FRAME session=%s\n' "$tag"
    exit 1
}
