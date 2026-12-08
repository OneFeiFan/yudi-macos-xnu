#!/system/bin/sh
set -eu
p=/sys/module/yudi_dma16/parameters
for i in $(seq 1 240); do
    read -r now _ </proc/uptime
    read -r normal <"$p/pool_stats"
    read -r display <"$p/scanout_pool_stats"
    printf '%s normal %s display %s\n' "$now" "$normal" "$display"
    sleep 1
done
