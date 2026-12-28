# SPDX-License-Identifier: MIT
# Inserted inside the REC-only lifetime kernel reader. It starts under the
# selection lock before the ready marker. REC stops it after guest halt.
rec_vm=/proc/sys/vm
rec_lease=0
rec_value() {
    # REC mksh reads one byte at a time. A sysctl can return EOF at offset one.
    cat "$rec_vm/$1"
}
rec_restore() {
    [ "$rec_lease" = 1 ] || return 0
    rec_lease=0
    if [ "$(rec_value clean_min_ratio)" != 0 ]; then
        echo 'FKI_REC_VM action=leave reason=changed' >&2
        return 0
    fi
    if printf '%s\n' "$rec_saved" > "$rec_vm/clean_min_ratio" &&
       [ "$(rec_value clean_min_ratio)" = "$rec_saved" ]; then
        echo "FKI_REC_VM action=restore clean_min=$rec_saved" >&2
    else
        echo 'FKI_REC_VM action=restore-failed' >&2
        return 1
    fi
}
rec_acquire() {
    [ "$(getprop init.svc.recovery)" = running ] &&
        [ "$(getprop ro.product.device)" = yudi ] &&
        [ "$(getprop twrp.user.0.decrypt)" = 1 ] &&
        [ -S /tmp/yudi-recovery-live/display.sock ] || return 1
    rec_enabled=$(rec_value workingset_protection) || return 1
    rec_saved=$(rec_value clean_min_ratio) || return 1
    rec_low=$(rec_value clean_low_ratio) || return 1
    rec_anon=$(rec_value anon_min_ratio) || return 1
    rec_swap=$(awk '$1=="SwapTotal:" {print $2}' /proc/meminfo) || return 1
    echo "FKI_REC_VM action=before enabled=$rec_enabled clean_min=$rec_saved clean_low=$rec_low anon_min=$rec_anon swap_kb=$rec_swap" >&2
    case "$rec_enabled:$rec_saved:$rec_low:$rec_anon:$rec_swap" in
        1:15:0:15:0) ;;
        1:0:0:15:0) echo 'FKI_REC_VM action=keep clean_min=0' >&2; return 0 ;;
        *) echo 'FKI_REC_VM action=refuse reason=unknown-profile' >&2; return 1 ;;
    esac
    trap 'rec_restore' EXIT
    trap 'exit 0' TERM INT
    rec_lease=1
    printf '0\n' > "$rec_vm/clean_min_ratio" || return 1
    [ "$(rec_value clean_min_ratio)" = 0 ] || return 1
    echo 'FKI_REC_VM action=apply clean_min=0' >&2
}
rec_acquire || exit 2
