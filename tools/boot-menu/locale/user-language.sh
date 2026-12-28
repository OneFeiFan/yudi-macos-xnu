#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Run in Terminal as the logged-in macOS user. Never replace a whole domain.
set -efu
export LC_ALL=C
umask 077
fail() { echo "YUDI_LANGUAGE refused=$1" >&2; exit 1; }
action=${1-check}
[ "$#" -le 1 ] || fail usage
case "$action" in check|apply|prefer-hans|restore) ;; *) fail usage ;; esac

desktop() {
    uid=$(/usr/bin/id -u) || fail user
    user=$(/usr/bin/id -un) || fail user
    case "$user" in root|Guest|guest|_*|''|*[!A-Za-z0-9_.-]*) fail account ;; esac
    [ "$uid" -ge 501 ] && [ "$uid" = "$(/usr/bin/id -ru)" ] &&
        [ "$uid" = "$(/usr/bin/stat -f %u /dev/console)" ] &&
        [ "$HOME" = "/Users/$user" ] && [ ! -L "$HOME" ] &&
        [ "$uid" = "$(/usr/bin/stat -f %u "$HOME")" ] &&
        /usr/bin/pgrep -u "$uid" -x Finder >/dev/null || fail not-console-user
}

# Only a nonempty array of ordinary language identifiers is replayable.
# Parse the system utility's output as data. Reject unfamiliar syntax.
languages() {
    [ "$(/usr/bin/defaults read-type NSGlobalDomain AppleLanguages)" = "Type is array" ] ||
        fail not-array
    raw=$(/usr/bin/defaults read NSGlobalDomain AppleLanguages) || fail unreadable
    printf '%s\n' "$raw" | /usr/bin/awk '
        { sub(/^[ \t]+/,""); sub(/[ \t]+$/,"") }
        NR==1 { if ($0!="(") exit 1; next }
        $0==")" && !done { done=1; next }
        {
            if (done || (n && !comma)) exit 1
            comma=sub(/,$/,"")
            if ($0~/^".*"$/) $0=substr($0,2,length($0)-2)
            if ($0!~/^[a-zA-Z][a-zA-Z][a-zA-Z]?([-_][a-zA-Z0-9]+)*$/) exit 1
            print; n++
        }
        END { if (!n || !done) exit 1 }
    ' || fail unsupported-language-list
}

has_chinese() {
    printf '%s\n' "$1" | /usr/bin/grep -Eiq '^(zh|zho|chi|yue)([-_]|$)'
}

# Preserve the exact spelling, region and relative order of existing tags.
hans_index() {
    printf '%s\n' "$1" | /usr/bin/awk '
        !i && tolower($0) ~ /^zh[-_]hans([-_]|$)/ { i=NR }
        END { print i+0 }
    '
}

hans_first() {
    printf '%s\n' "$1" | /usr/bin/awk -v i="$2" '
        { tags[NR]=$0 }
        END {
            if (i) print tags[i]; else print "zh-Hans"
            for (n=1;n<=NR;n++) if (n!=i) print tags[n]
        }
    '
}

same_backup() {
    [ -f "$backup" ] && [ ! -L "$backup" ] &&
        [ "$(/usr/bin/stat -f %u "$backup")" = "$uid" ] &&
        printf '%s\n' "$saved" | /usr/bin/cmp -s "$backup" -
}

desktop
backup="$HOME/.yudi-AppleLanguages-v1"
lock="$backup.lock"
if [ "$action" != check ]; then
    /bin/mkdir "$lock" || fail busy
    trap '/bin/rmdir "$lock"' EXIT
    trap 'exit 1' HUP INT TERM
fi
current=$(languages)
if [ "$action" = check ]; then
    region=$(/usr/bin/defaults read NSGlobalDomain AppleLocale 2>/dev/null || echo unknown)
    printf 'AppleLocale=%s\nAppleLanguages\n%s\n' "$region" "$current"
    if [ -e "$backup" ]; then echo "YUDI_LANGUAGE backup=present"; fi
    exit 0
fi
if [ "$action" != restore ]; then
    if [ "$action" = apply ]; then
        if has_chinese "$current"; then
            echo 'YUDI_LANGUAGE unchanged=chinese-present'
            exit 0
        fi
        saved=$current
        target=$(printf 'zh-Hans\n%s' "$current")
    else
        index=$(hans_index "$current")
        if [ "$index" = 1 ]; then
            echo 'YUDI_LANGUAGE unchanged=simplified-first'
            exit 0
        fi
        saved=$(printf '# prefer-hans %s\n%s' "$index" "$current")
        target=$(hans_first "$current" "$index")
    fi
    [ ! -e "$backup" ] && [ ! -L "$backup" ] || fail previous-backup
    (set -C; printf '%s\n' "$saved" > "$backup") || fail backup
else
    [ -f "$backup" ] && [ ! -L "$backup" ] &&
        [ "$(/usr/bin/stat -f %u "$backup")" = "$uid" ] || fail no-backup
    saved=$(/usr/bin/awk '
        NR==1 && /^# prefer-hans [0-9]+$/ { print; next }
        !/^[a-zA-Z][a-zA-Z][a-zA-Z]?([-_][a-zA-Z0-9]+)*$/ { exit 1 }
        { print; n++ }
        END { if (!n) exit 1 }
    ' "$backup") || fail invalid-backup
    case "$saved" in
        '# prefer-hans '*)
            target=$(printf '%s\n' "$saved" | /usr/bin/awk 'NR>1')
            index=$(hans_index "$target")
            [ "$index" != 1 ] &&
                [ "$saved" = "$(printf '# prefer-hans %s\n%s' "$index" "$target")" ] ||
                fail invalid-backup
            expected=$(hans_first "$target" "$index")
            ;;
        *)
            # An old unmarked apply could only have prepended zh-Hans.
            target=$saved
            if has_chinese "$target"; then fail invalid-backup; fi
            expected=$(printf 'zh-Hans\n%s' "$target")
            ;;
    esac
    [ "$current" = "$expected" ] || [ "$current" = "$target" ] || fail changed-since-apply
fi
desktop
same_backup || fail changed-backup
[ "$(languages)" = "$current" ] || fail changed-before-write
if [ "$target" != "$current" ]; then
    # The parser admits only alphanumeric tags with dashes/underscores.
    IFS='
'
    set -- $target
    /usr/bin/defaults write NSGlobalDomain AppleLanguages -array "$@" || fail write
    [ "$(languages)" = "$target" ] || fail readback
fi
if [ "$action" = restore ]; then
    same_backup || fail changed-backup
    /bin/rm "$backup"
fi
printf 'YUDI_LANGUAGE action=%s verified=1\n' "$action"
