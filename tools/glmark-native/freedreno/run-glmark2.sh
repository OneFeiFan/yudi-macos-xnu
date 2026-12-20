#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Run from an extracted kit as the user logged into the graphical session.
set -eu
cd "$(dirname "$0")"
case "${1:-}" in
    window) exe=./glmark2-window; mode=window; shift ;;
    offscreen) exe=./glmark2; mode=offscreen; shift ;;
    *) echo "usage: $0 window|offscreen [glmark2 options]" >&2; exit 2 ;;
esac
if [ "$(id -u)" = 0 ] || [ "$(id -u)" != "$(stat -f %u /dev/console)" ]; then
    echo "Run glmark2 as the logged-in desktop user." >&2
    exit 2
fi
for arg in "$@"; do
    case "$arg" in
        --data-path*|--off-screen*|--frame-end*)
            echo "Use the bundled data and the selected presentation mode." >&2
            exit 2 ;;
    esac
done
test -x "$exe" && test -r data.sha256 || exit 2
[ "$(wc -l <data.sha256)" -eq 136 ] || exit 2
/usr/bin/shasum -a 256 -c data.sha256 >/dev/null || exit 2
if [ "$mode" = offscreen ]; then set -- --off-screen "$@"; fi
exec "$exe" "$@"
