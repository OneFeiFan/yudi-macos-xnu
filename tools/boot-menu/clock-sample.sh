#!/bin/sh
# SPDX-License-Identifier: MIT
# Run with sh at each endpoint. Only emit local time, never set the clock.
set -eu
export LC_ALL=C
fail() { printf 'YUDI_CLOCK_INCOMPLETE reason=%s\n' "$1" >&2; exit 2; }
[ "$#" = 2 ] || fail arguments
role=$1 tag=$2
case "$tag" in ''|*[!A-Za-z0-9_-]*) fail tag ;; esac
[ "${#tag}" -le 32 ] || fail tag
stamp() { date '+%s %z'; }  # POSIX epoch, local UTC offset for display only
uptime() { cat /proc/uptime | awk 'NR==1 {print $1}'; }
session() {
    boot=$(cat /proc/sys/kernel/random/boot_id) || fail boot
    state=$(cat /data/adb/yudi-macos/.recovery-result) || fail result
    id=$(printf '%s\n' "$state" | awk -F= '
        $1=="format" && $2=="YUDI_REC1" {f++}
        $1=="step" && $2=="monitor" {m++}
        $1=="status" && $2=="presented" {p++}
        $1=="session" && NF==2 {s++; id=$2}
        END {if (f==1 && m==1 && p==1 && s==1) print id; else exit 1}
    ') || fail not-presented
    case "$id" in "$boot"-*) owner=${id#"$boot"-} ;; *) fail stale-boot ;; esac
    case "$owner" in ''|0*|*[!0-9]*) fail owner ;; esac
    row=$(cat "/proc/$owner/stat") || fail process
    start=$(printf '%s\n' "$row" | awk '{sub(/^[0-9]+ [(].*[)] /,"");print $20}')
    case "$start" in ''|*[!0-9]*) fail start-time ;; esac
    cat /sys/module/xnu/parameters/disk >/dev/null || fail xnu
    printf '%s-%s\n' "$id" "$start"
}
case "$role" in
    host)
        [ "$(uname -s)" = Linux ] || fail host
        sid=$(session) || exit 2
        lo=$(uptime)
        epoch=$(stamp) || fail date
        hi=$(uptime)
        [ "$sid" = "$(session)" ] || fail changed-session
        [ -n "$lo" ] && [ -n "$hi" ] || fail uptime
        printf 'YUDI_CLOCK1 host %s %s %s %s %s\n' "$tag" "$epoch" "$sid" "$lo" "$hi"
        ;;
    guest|reference)
        if [ "$role" = guest ]; then [ "$(uname -s)" = Darwin ] || fail guest; fi
        epoch=$(stamp) || fail date
        printf 'YUDI_CLOCK1 %s %s %s\n' "$role" "$tag" "$epoch"
        ;;
    *) fail role ;;
esac
