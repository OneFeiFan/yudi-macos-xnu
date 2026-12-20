#!/system/bin/sh
# Read only the identity of the live kit, falling back to the selected kit.
set -eu
r=/data/adb/yudi-macos

# On demand only. Do not return filenames, process arguments, IPs or log lines.
sample() {
    test -r "$1" && IFS= read -r v < "$1" && printf '%s\n' "$v" || :
}
number() {
    value=$(sample "$2")
    case "$value" in ''|*[!0-9]*) return;; esac
    printf '%s=%s\n' "$1" "$value"
}
# Match one live display bridge by its boot ID, PID, start time and executable.
# Old CSVs remain on disk across launches, even when a different kit is live.
live_display() {
    fw=$(sample /sys/module/firmware_class/parameters/path)
    dir=${fw%/firmware}
    [ "$fw" = "$dir/firmware" ] || return 1
    printf '%s\n' "$dir" | grep -Eq '^/data/adb/yudi-macos/releases/kit-[a-f0-9]{16}$' || return 1
    [ "$(readlink -f "$dir")" = "$dir" ] || return 1
    disk=$(sample /sys/module/xnu/parameters/disk)
    case "$disk" in /data/local/tmp/*) ;; *) return 1;; esac
    [ "$disk" = "$(sample "$dir/WORK-DISK")" ] || return 1
    logs=$disk.yudi/visible-ab
    [ "$(readlink -f "$logs")" = "$logs" ] || return 1
    boot=$(sample /proc/sys/kernel/random/boot_id)
    [ -n "$boot" ] || return 1
    for marker in "$logs"/zero-diag-*.bridge.pid; do
        [ -f "$marker" ] && [ ! -L "$marker" ] || continue
        b=${marker%.bridge.pid}
        pid=$(sample "$marker")
        case "$pid" in ''|*[!0-9]*) continue;; esac
        [ -r "/proc/$pid/stat" ] && [ "$(sample "$b.boot-id")" = "$boot" ] || continue
        stamp=$(sample "$b.bridge.starttime")
        [ -n "$stamp" ] && [ "$(awk '{sub(/^[0-9]+ [(].*[)] /,"");print $20}' "/proc/$pid/stat")" = "$stamp" ] || continue
        tr '\000' '\n' <"/proc/$pid/cmdline" | grep -Fxq "$dir/bin/display-bridge" || continue
        [ -f "$b.frames.csv" ] && [ ! -L "$b.frames.csv" ] || continue
        frame=$(tail -n 1 "$b.frames.csv")
        case "$frame" in ''|boottime_ns,*) echo display=waiting; return;; esac
        # This reflects one submitted frame only. A quiet screen can be idle.
        if printf '%s\n' "$frame" | grep -Eq '^[0-9]+,[1-9][0-9]*,shared,1,0$'; then
            fields=${frame#*,}
            echo display=single
            printf 'serial=%s\n' "${fields%%,*}"
        else
            echo display=unknown
        fi
        return
    done
    return 1
}
if [ "${1:-}" = --status ]; then
    battery=/sys/class/power_supply/battery
    number charge "$battery/capacity"
    case "$(sample "$battery/status")" in
        Charging) echo battery=charging;;
        Discharging) echo battery=discharging;;
        Full) echo battery=full;;
        'Not charging') echo battery=idle;;
    esac
    awk '$1=="MemAvailable:" && $2~/^[0-9]+$/ && $3=="kB"{print "free_kib=" $2;exit}' /proc/meminfo || :
    if [ -e /sys/module/xnu/parameters/disk ]; then
        live_display || echo display=loaded
        nic=/sys/class/net/xnu0
        flags=$(sample "$nic/flags")
        case "$flags" in
            0x*[13579bBdDfF]) echo net=up
                number rx "$nic/statistics/rx_bytes"
                number tx "$nic/statistics/tx_bytes";;
            0x*) echo net=down;;
        esac
    else
        echo display=off
    fi
    exit 0
fi
sed -n 's/^version=//p' /data/adb/modules/yudi.macos.launcher/module.prop
if test -e "$r/.upgrade-pending"; then echo pending; exit 0; fi
if test -e /sys/module/xnu/parameters/disk; then
    base=$(cat /sys/module/firmware_class/parameters/path)
    dir=${base%/firmware}
    label=live
elif test -f "$r/active.conf"; then
    dir="$r/releases/$(sed -n 's/^revision=//p' "$r/active.conf")"
    label=selected
else
    echo none; exit 0
fi
echo "$label"
printf '%s\n' "$dir" | grep -Eq '^/data/adb/yudi-macos/releases/kit-[a-f0-9]{16}$' || exit 0
test "$(readlink -f "$dir")" = "$dir" || exit 0
test -f "$dir/INSTALLER-REVISION" && head -c 41 "$dir/INSTALLER-REVISION" || true
