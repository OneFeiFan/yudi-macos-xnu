# Shared by the offline kit and the paired B13 boot probe. Read-only.
yudi_fki_host() {
    # FKI can select and clear a legacy block before returning its handle.
    # Check the active kernel before requesting even the first allocation.
    cmdline=; IFS= read -r cmdline < "$1/cmdline" || return 1
    case " $cmdline " in
        *' mem='*|*' fki_mapped_carve='*)
            echo 'limited Linux RAM or mapped carve-out' >&2; return 1 ;;
    esac
    for param in carve_mb reserve_mb mapped_carve_size; do
        value=; IFS= read -r value < "$2/$param" || return 1
        if [ "$value" != 0 ]; then
            echo "fixed FKI memory is active: $param" >&2; return 1
        fi
    done
}

# The arguments are the mode, procfs root and FKI parameter directory.
yudi_fki_budget() {
    case "$1" in
        desktop) ram_min=3072 ;;
        install|restore) ram_min=2048 ;;
        *) echo 'unknown guest mode' >&2; return 1 ;;
    esac
    yudi_fki_host "$2" "$3" || return 1
    # XNU clamps cpus to fki_num_cpus() - cpu_first. FKI counts all
    # online CPUs, then looks up each physical ID. A missing little core
    # also shortens the guest even if CPUs 4..7 are still up.
    mask=0
    while read -r cpu counts; do
        case "$cpu" in
            cpu[0-7]) mask=$((mask | (1 << ${cpu#cpu}))) ;;
        esac
        [ "$mask" -ne 255 ] || break
    done < "$2/stat" || return 1
    if [ "$mask" -ne 255 ]; then
        echo "FKI needs online CPUs 0-7 for cpu_first=4 cpus=4 (mask=$mask)" >&2
        return 1
    fi
    total_kb=; free_kb=
    while read -r key amount unit extra; do
        case "$key" in MemTotal:|MemFree:) ;; *) continue ;; esac
        case "$amount" in ''|0*|*[!0-9]*|?????????*) return 1 ;; esac
        [ "$unit" = kB ] && [ -z "$extra" ] || return 1
        case "$key" in
            MemTotal:) [ -z "$total_kb" ] || return 1; total_kb=$amount ;;
            MemFree:) [ -z "$free_kb" ] || return 1; free_kb=$amount ;;
        esac
    done < "$2/meminfo" || return 1
    [ -n "$total_kb" ] && [ -n "$free_kb" ] && [ "$free_kb" -le "$total_kb" ] || return 1
    # si_meminfo().freeram is MemFree. Reclaimable cache is not free yet.
    # Round the host margin up to a run. Reserve room for the largest
    # possible bootstrap payload. These are lab limits, not SKU profiles.
    host_guard=$(( (total_kb + 524287) / 524288 * 64 ))
    if [ "$host_guard" -lt 1024 ]; then host_guard=1024; fi
    limit=$((free_kb / 1024 - host_guard - 512))
    if [ "$limit" -lt "$ram_min" ]; then
        echo "insufficient free RAM: free_kb=$free_kb guard_mb=$host_guard min_mb=$ram_min" >&2
        return 1
    fi
    ram=$((limit / 64 * 64))
    # The allocator rounds target+boot DOWN to 64 MiB, but its floor
    # includes the exact boot bytes. At the minimum allow one extra unit
    # from the 512 MiB cushion. A viable first run always leaves >=64 MiB
    # to the guest allocator, so boot itself cannot exceed 448 MiB.
    if [ "$ram" -eq "$ram_min" ]; then ram=$((ram + 64)); fi
    if [ "$ram" -gt 15872 ]; then ram=15872; fi
    printf 'FKI_BUDGET total_kb=%s free_kb=%s host_guard_mb=%s ram_min_mb=%s ram_mb=%s\n' \
        "$total_kb" "$free_kb" "$host_guard" "$ram_min" "$ram"
}
