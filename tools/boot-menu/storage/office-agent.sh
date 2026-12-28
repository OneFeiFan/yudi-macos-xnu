#!/bin/sh
# SPDX-License-Identifier: MIT
# Explicit foreground macOS user agent. No root, login item or desktop scripting.
set -efu
owner=$(/usr/bin/id -u)
case "$owner" in ''|*[!0-9]*) exit 1 ;; esac
[ "$owner" -ge 501 ] && [ "$owner" = "$(/usr/bin/id -ru)" ] || exit 1
desktop() {
    [ "$owner" = "$(/usr/bin/stat -f %u /dev/console)" ] &&
        /usr/bin/pgrep -u "$owner" -x Finder >/dev/null
}
read_host() {
    # Require exactly one decimal OSNumber. Never interpret ioreg output as code.
    report=$(/usr/sbin/ioreg -r -c XnuInput -d 1 -l) || return 1
    printf '%s\n' "$report" | LC_ALL=C /usr/bin/awk '
        $0 ~ /"YudiOfficeStatus" = / {
            n++
            if ($(NF-2)=="\"YudiOfficeStatus\"" && $(NF-1)=="=" &&
                $NF~/^[1-9][0-9]*$/ && $NF+0<=2147483647) v=$NF
        }
        END { if(n==1 && v!="") print v; else exit 1 }'
}
read_apfs() {
    # Blocks available to this user on the filesystem holding their home.
    report=$(LC_ALL=C /bin/df -kP "$HOME") || return 1
    printf '%s\n' "$report" | LC_ALL=C /usr/bin/awk '
        NR==2 && $1~/^\/dev\/disk/ && $4~/^[0-9]+$/ && $5~/^[0-9]+%$/ {
            print $4+0<=262144 ? 3 : $4+0<=1048576 ? 2 : 1
        }'
}
# Each independent incident remembers the highest level already posted.
# Two consecutive valid normal samples rearm. Unknown never means recovered.
advance() {
    previous=$1
    level=$2
    next=$((previous % 4))
    if [ "$level" = 1 ] && [ "$next" != 0 ]; then
        if [ "$previous" -ge 4 ]; then next=0; else next=$((next + 4)); fi
    elif [ "$level" -gt 1 ] && [ "$level" -gt "$next" ]; then
        next=$level
        [ "$level" -le "$severity" ] || severity=$level
        message="$message$3"
    fi
}
post() {
    # This posts a notification for the current user, never activates an app.
    /usr/bin/osascript -e 'on run argv' \
        -e 'display notification (item 2 of argv) with title (item 1 of argv)' \
        -e 'end run' "$1" "$2" </dev/null
}
sample() {
    now=$(/bin/date +%s) || now=0
    word=$(read_host) || word=0
    stamp=$((word / 16))
    power=0 space=0
    # One reading after login, resume or a gap cannot prove host liveness.
    if [ "$stamp" != "$last" ]; then
        if [ "$last" -gt 0 ] && [ "$stamp" -gt "$last" ] &&
           [ $((stamp-last)) -le 45 ] && [ "$seen" -gt 0 ] &&
           [ "$now" -ge "$seen" ] && [ $((now-seen)) -le 45 ]; then
            power=$((word % 4))
            space=$((word / 4 % 4))
        fi
        last=$stamp seen=$now
    else
        # No new host reading: preserve host incidents including rearm state.
        if [ "$stamp" -gt 0 ] && [ "$now" -ge "$seen" ] &&
           [ $((now-seen)) -le 45 ]; then power=-1 space=-1; fi
    fi
    home=$(read_apfs) || home=0
    home=${home:-0}
    severity=0 message=
    new_p=$p new_s=$s
    if [ "$power" -ge 0 ]; then
        advance "$p" "$power" '平板电量低，请接入电源。'
        new_p=$next
        advance "$s" "$space" '平板存储余量低，请暂停大文件写入。'
        new_s=$next
    fi
    advance "$a" "$home" 'macOS 用户卷空间不足，请检查可用空间。'
    new_a=$next
    [ "$cooldown" = 0 ] || cooldown=$((cooldown - 1))
    if [ "$severity" -gt 0 ]; then
        if [ "$cooldown" -gt 0 ] && [ "$severity" -le "$failed" ]; then return; fi
        title='yudi · 请及时保存'
        [ "$severity" != 3 ] || title='yudi · 紧急提醒'
        desktop || exit 0
        if ! post "$title" "$message"; then
            failed=$severity cooldown=4
            printf 'YUDI_OFFICE notification=failed severity=%s\n' "$severity" >&2
            return
        fi
        failed=0 cooldown=0
        printf 'YUDI_OFFICE notification=submitted severity=%s\n' "$severity"
    fi
    p=$new_p s=$new_s a=$new_a
}
[ "$#" = 1 ] && [ "$1" = --watch ] || exit 2
desktop || exit 1
trap 'exit 0' HUP INT TERM
last=0 seen=0 p=0 s=0 a=0 cooldown=0 failed=0
while desktop; do
    sample
    /bin/sleep 15
done
