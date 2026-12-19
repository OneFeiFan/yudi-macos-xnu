set -euo pipefail
. "$(dirname "$0")/env.sh"
d="$1"
log="$d/arm.log";if test "$d" = abc;then log="$d/combo-arm.log";fi
. "$d/session.sh"
printf '. "%s/diag/session.sh"\npreflight\ngrep GPU_DIAGNOSTICS_READY "$t/arm.log"\n' "$Y" | a
grep -q 'panel=captured' "$log"
grep -Eq 'source_fd=.* captured' "$log"
grep -Eq '^KGSL [1-9][0-9]* [1-9][0-9]* IRQ [1-9][0-9]*' "$log"
grep -E 'KGSL|panel=captured|source_fd=.* captured|GPU_DIAGNOSTICS_READY' "$log" |cut -c1-140
