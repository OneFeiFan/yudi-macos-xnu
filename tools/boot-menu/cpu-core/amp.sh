# Yudi has four small cores, then a three-core and a one-core performance
# domain. Only tell AMP about E/P when that order and all capacities agree.
yudi_amp_probe() {
    [ "$rec_cpus,$rec_first" = 8,0 ] || return 1
    first=0
    for id in 0 1 2 3 4 5 6 7; do
        cap=$(cat "$1/cpu$id/cpu_capacity" 2>/dev/null) || return 1
        case "$cap" in ''|*[!0-9]*) return 1 ;; esac
        [ "$cap" -gt 0 ] && [ "$cap" -le 1024 ] || return 1
        case "$id" in
            0) first=$cap ;;
            1|2|3) [ "$cap" = "$first" ] || return 1 ;;
            *) [ "$cap" -gt "$first" ] || return 1 ;;
        esac
    done
}
if (yudi_amp_probe /sys/devices/system/cpu); then
    set -- "$@" yudi_amp=1
    echo 'YUDI_AMP E=0-3 P=4-7'
else
    echo 'YUDI_AMP legacy'
fi
