#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Finder entry. Use the foreground account and the existing preference writer.
set -eu
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
umask 077
[ "$#" = 0 ] && [ "$(/usr/bin/uname -s)" = Darwin ] || exit 2
unset CDPATH
cd -P "$(/usr/bin/dirname "$0")"
for file in FirstUse.applescript user-language.sh; do
    [ -f "$file" ] && [ ! -L "$file" ] || exit 1
done
show() { /usr/bin/osascript ./FirstUse.applescript "$1"; }
if ! state=$(/bin/sh ./user-language.sh check); then
    show unavailable
    exit 1
fi
if printf '%s\n' "$state" | /usr/bin/grep -qx 'YUDI_LANGUAGE backup=present'; then
    mode=backed
else
    mode=start
fi
choice=$(show "$mode") || exit 1
case "$mode/$choice" in
    */cancel) exit 0 ;;
    */settings) exec /usr/bin/open -b com.apple.systempreferences ;;
    start/prefer-hans|backed/restore) ;;
    *) exit 1 ;;
esac
# Declining the confirmation never reaches the writer. Do not guess what to
# restore if the user signed out or preferences changed during the dialog.
[ "$(/bin/sh ./user-language.sh check)" = "$state" ] || { show changed; exit 1; }
if result=$(/bin/sh ./user-language.sh "$choice"); then
    case "$result" in
        'YUDI_LANGUAGE unchanged=simplified-first') show unchanged ;;
        "YUDI_LANGUAGE action=$choice verified=1") show saved ;;
        *) show unavailable; exit 1 ;;
    esac
else
    show unavailable
    exit 1
fi
