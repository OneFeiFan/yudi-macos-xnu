#!/system/bin/sh
set -eu
set -o pipefail
if [ "$1" = recovery ]; then
    # The menu needs the guest halt even after a long desktop session.
    # Keep just one reader. Bound the startup transcript and always flush
    # this session's two essential messages, including after the byte limit.
    case "$2" in zero-diag-recovery-?*) ;; *) exit 2 ;; esac
    case "$2" in *[!a-zA-Z0-9_-]*) exit 2 ;; esac
    printf 'KERNEL_CAPTURE lifetime=recovery max_bytes=67108864 source=dmesg-follow\n' >&2
    dmesg -w | LC_ALL=C awk -v marker="YUDI_STARTUP_CAPTURE_READY $2" -v budget=67108864 '
        !armed && $0 ~ (marker "$") { armed=1; print; fflush(); next }
        # Keep old sessions out of the receipt reader even for tag prefixes.
        /YUDI_STARTUP_CAPTURE_READY / { next }
        armed && !done && /xnu: guest halted, run ended/ { done=1; print; fflush(); next }
        !full {
            bytes += length($0)+1
            if (bytes <= budget) print
            else { full=1; print "YUDI_RECOVERY_LOG_LIMIT"; fflush() }
        }
    '
    exit 0
fi
seconds=$1
printf 'KERNEL_CAPTURE seconds=%s max_bytes=67108864 source=dmesg-follow\n' "$seconds" >&2
# Preserve the existing ring as well as new messages, without clearing it.
timeout "$seconds" dmesg -w | head -c 67108864
