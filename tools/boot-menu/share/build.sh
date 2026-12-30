#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# The FILE-8 build with the shared folder's address added. Same station, same
# flags and outputs as files/build-pick.sh, which other kits pin and which
# therefore stays untouched.
set -euo pipefail
[[ $# == 2 ]] || { echo 'usage: build.sh STATION NEW_DIR' >&2; exit 2; }
here=$(realpath -e "$(dirname "$0")")
recipe=$here/../files/build-pick.sh
old='python3 -B "$d/pick-stage.py" "$stage"'
[[ $(grep -Fxc "$old" "$recipe") == 1 ]] || { echo 'review files/build-pick.sh' >&2; exit 1; }
text=$(<"$recipe")
# $0 stays the original path, the recipe finds its sources through it.
exec bash -c "${text/"$old"/"python3 -IB '$here/stage.py' \"\$stage\""}" "$(realpath -e "$recipe")" "$@"
