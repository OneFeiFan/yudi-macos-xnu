#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Reproduce only the recovery image, never install an image or run a guest.
set -euo pipefail
umask 022
fail() { printf '%s\n' "$*" >&2; exit 1; }
mode=all
if (( $# == 5 )); then mode=$1; shift; fi
[[ $# == 4 && $UID != 0 ]] ||
    fail "usage: bash build.sh [prepare|build|verify] FOX16 DEVICE PRIVATE out/NEW"
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(realpath -e "$here/../../..")
menu=$repo/tools/boot-menu
base=$(realpath -e "$1")
device=$(realpath -e "$2")
private=$(realpath -e "$3")
work=$(realpath -m "$4")
[[ -d "$base/bootable/recovery" && -f "$base/build/envsetup.sh" && -f "$device/macos/ramdisk.sha256" ]]
[[ $work == "$repo"/out/* && $work != "$base"/* && $base != "$work"/* && ! -L $4 ]]
[[ $work$base$private$device != *[!a-zA-Z0-9_./-]* ]] || fail "Use plain local Linux paths"
[[ -x $private/tools/python/bin/python3 ]]
export PATH="$private/tools/python/bin:/usr/local/bin:/usr/bin:/bin"
export LC_ALL=C.UTF-8 LANGUAGE=C TZ=Asia/Shanghai PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
unset PYTHONPATH PYTHONHOME
case "$mode" in all|prepare|build|verify) ;; *) fail "Unknown stage";; esac
if [[ $mode == all || $mode == prepare ]]; then
    [[ ! -e $work && ! -L $work ]] || fail "Use an empty, new output path"
    mkdir -p "$(dirname "$work")"
    mkdir -m 700 "$work"
    mkdir "$work"/{src,upper,layer,home}
    printf '%s\n' "$base" "$device" "$private" >"$work/paths"
    python3 -IB "$here/recipe.py" restore "$private/fox" "$work/objects"
    python3 -IB "$menu/recovery-kit.py" --base "$base" --device "$device" --output "$work/inputs"
    python3 -IB "$here/desktop/ui/build.py" "$private/MacOSX26.1.sdk" "$work/desktop"
    python3 -IB "$here/helpers.py" "$private" "$work/helpers" "$work/desktop"
    python3 -IB "$here/pack.py" resources "$base" "$device" "$work"
    nice -n 15 python3 -IB "$menu/fox-inputs.py" "$base" "$work/ref-files"
    (cd "$work"
        find inputs helpers/system ref-files objects -type f -print0 |
            LC_ALL=C sort -z | xargs -0 sha256sum > inputs.sha256
    )
    python3 -IB "$here/theme.py" "$work"
    printf 'YUDI_FOX_PREPARED %s\n' "$work"
fi
if [[ $mode == all || $mode == build ]]; then
    printf '%s\n' "$base" "$device" "$private" | cmp - "$work/paths"
    [[ ! -e "$work/recovery.img" && ! -L "$work/recovery.img" ]]
    (cd "$work" && sha256sum --quiet -c inputs.sha256)
    python3 -IB "$menu/fox-inputs.py" "$base" "$work/ref-files" --revisions-only
    bash "$here/ninja.sh" "$base" "$work"
    python3 -IB "$here/pack.py" pack "$base" "$device" "$work"
elif [[ $mode == verify ]]; then
    python3 -IB "$here/pack.py" verify "$base" "$device" "$work"
fi
