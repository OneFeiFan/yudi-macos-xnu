# SPDX-License-Identifier: MIT
if [ "$1" = desktop ]; then
    rec_cma_kb=0
    while read -r key amount unit extra; do
        [ "$key" = CmaFree: ] || continue
        case "$amount" in ''|*[!0-9]*|?????????*) fail "bad CmaFree" ;; esac
        [ "$unit" = kB ] && [ -z "$extra" ] || fail "bad CmaFree unit"
        rec_cma_kb=$amount
        break
    done < /proc/meminfo || fail "read CmaFree"
    host_guard=$(( (rec_cma_kb + 1023) / 1024 + 3072 ))
    if [ "$host_guard" -lt 4096 ]; then host_guard=4096; fi
    rec_goal=$(( (free_kb / 1024 - host_guard - 256) / 256 * 256 ))
    if [ "$rec_goal" -gt 9216 ]; then rec_goal=9216; fi
    ram=$((rec_goal - 64))
    echo "FKI_REC_GUARD free_kb=$free_kb cma_kb=$rec_cma_kb host_guard_mb=$host_guard target_mb=$rec_goal"
    if [ "$ram" -lt "$ram_min" ]; then fail "insufficient free RAM for REC desktop"; fi
    echo "FKI_REC boot_bytes=94846976 margin_mb=256 ram_mb=$ram"
fi
