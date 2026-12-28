#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Rebuild OrangeFox's recovery executable from a completed yudi build.
# The two passes have independent copy-on-write object and source trees.
set -euo pipefail
[[ $UID != 0 && ( $# == 3 || ( $# == 5 && $4 == --history ) ) ]] || {
    echo "usage: bash relink-mtp.sh FOX16 ORIGINAL_BUILD out/NEW_DIR [--history KIT]" >&2; exit 2;
}
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(cd "$here/../.." && pwd -P)
base=$(realpath -e "$1")
orig=$(realpath -e "$2")
out=$(realpath -m "$3")
[[ $out == "$repo"/out/* && $out != "$orig"/* && $out != "$base"/* && $orig == "$repo"/out/* ]]
[[ $orig$base$out != *[!a-zA-Z0-9_./-]* && ! -e $out && ! -L $out ]]
[[ $(cat "$orig/source") == "$base" && -d $orig/src && ! -L $orig/src ]]
umask 022
prod=$orig/objects/target/product/yudi
exe=recovery/root/system/bin/recovery
echo "04c5acfbcb751855cf2a030f8a2c45e4188f405568931451a2a6018655f50e52  $prod/$exe" | sha256sum -c --quiet -
(cd "$orig" && sha256sum --quiet -c inputs.sha256)
mkdir "$out"
passes=(control idle)
files=${YUDI_REC_FILES:-0}
[[ $files == 0 || ( $files == 1 && $# == 5 ) ]]
approve=${YUDI_REC_APPROVE:-0}
[[ $approve == 0 || ( $approve == 1 && $files == 1 ) ]]
combined=${YUDI_REC_JOINT_MENU:-0}
[[ $combined == 0 || ( $combined == 1 && $approve == 1 ) ]]
onboard=${YUDI_REC_ONBOARD:-0}
[[ $onboard == 0 || ( $onboard == 1 && $combined == 1 ) ]]
dual=${YUDI_REC_SWITCH_DIR:-}
if [[ -n $dual ]]; then
    [[ $onboard == 1 ]]
    dual=$(realpath -e "$dual")
fi
if [[ $# == 5 ]]; then
    # Original object tree and stock executable are pinned above. Recompute
    # the new menu and every affected compilation unit from the pinned inputs.
    kit=$(realpath -e "$5")
    [[ $kit == "$repo"/out/* ]]
    (cd "$kit" && sha256sum --quiet -c SHA256SUMS)
    cmp "$kit/REVISIONS" "$orig/kit/REVISIONS"
    cmp "$kit/idle-mtp.patch" "$here/idle-mtp.patch"
    python3 -B - "$here" "$orig/inputs" "$kit" "$out" <<'PY'
from pathlib import Path
import runpy, sys
here, inputs, kit, out = map(Path, sys.argv[1:])
r = runpy.run_path(str(here/'recovery-kit.py'))
patch = r['MENU']['source_patch'](b'yudi_first_login' in (kit/r['MENU']['PATCH']).read_bytes())
if patch != (kit/r['MENU']['PATCH']).read_bytes():
    raise ValueError('Different menu source')
device = r['device_patches'](inputs/'device/xiaomi/yudi', inputs/'bootable/recovery',
                             inputs/'system/vold', out/'menu', patch, (kit/'idle-mtp.patch').read_bytes())
if device != (kit/'yudi-device-menu.patch').read_bytes():
    raise ValueError('Different device overlay')
for name in ['twrp.cpp', 'startupArgs.cpp', 'gui/pages.cpp', 'partition.cpp',
             'minuitwrp/events.cpp', 'minuitwrp/graphics.cpp', 'minuitwrp/graphics_drm.cpp']:
    if (out/'menu'/name).read_bytes() != (inputs/'bootable/recovery'/name).read_bytes():
        raise ValueError('Outside the incremental menu changes: ' + name)
PY
    if [[ $files == 1 ]]; then
        python3 -IB "$here/files/menu-overlay.py" "$orig/inputs/bootable/recovery" "$out/menu"
        if [[ $approve == 1 ]]; then
            python3 -IB "$here/wifi/approve/overlay.py" "$out/menu"
            if [[ -n $dual ]]; then
                python3 -IB "$here/wifi/switch/menu/release.py" overlay "$dual" "$out/menu"
            fi
        fi
    fi
    cp "$kit/SHA256SUMS" "$out/kit.sha256"
    passes=(history)
fi
for pass in "${passes[@]}"; do
    d=$out/$pass
    mkdir -p "$d"/{source,work,objects,layer,patched/gui,home}
    for file in gui/gui.cpp partitions.hpp partitionmanager.cpp; do
        if [[ $pass == history ]]; then
            cp "$out/menu/$file" "$d/patched/$file"
        else
            cp "$orig/inputs/bootable/recovery/$file" "$d/patched/$file"
        fi
    done
    if [[ $pass == history ]]; then
        if [[ $files == 1 ]]; then
            if [[ $approve == 1 ]]; then
                cp "$out/menu/gui/yudi-approve.hpp" "$d/patched/gui/"
            fi
            # A read-only per-file mount cannot supply an additional header.
            # Give only the GUI its own copy; inputs and existing objects stay read-only.
            cp -a "$orig/inputs/bootable/recovery/gui/." "$d/patched/gui/"
            cp "$out/menu/gui/"{fileselector.cpp,pages.cpp,text.cpp,pick.hpp,gui.cpp} "$d/patched/gui/"
        fi
        cp "$out/menu/gui/"{action.cpp,objects.hpp,yudi-once.hpp} "$d/patched/gui/"
    elif [[ $pass == idle ]]; then
        (cd "$d/patched" && git apply --no-index --whitespace=error "$here/idle-mtp.patch")
    fi
    nice -n 12 unshare -Ur -m --propagation private -- bash -euo pipefail -s -- \
        "$base" "$orig" "$d" "$(id -u)" "$(id -g)" <<'MOUNT'
base=$1
orig=$2
dest=$3
src=$orig/src
mount -t overlay overlay -o "userxattr,lowerdir=$base,upperdir=$dest/source,workdir=$dest/work" "$src"
mkdir "$src/out"
mount -t overlay overlay -o "userxattr,lowerdir=$orig/objects,upperdir=$dest/objects,workdir=$dest/layer" "$src/out"
readonly_bind() {
    [[ $(realpath -e "$2") == "$2" ]]
    mount --bind "$1" "$2"
    mount -o remount,bind,ro "$2"
}
for dir in bootable/recovery device/xiaomi/yudi system/vold; do
    readonly_bind "$orig/inputs/$dir" "$src/$dir"
done
while IFS= read -r -d '' file; do
    readonly_bind "$file" "$src/${file#"$orig/inputs/ref-files/"}"
done < <(find "$orig/inputs/ref-files" -type f -print0)
for file in partitions.hpp partitionmanager.cpp; do
    readonly_bind "$dest/patched/$file" "$src/bootable/recovery/$file"
done
if [[ -e $dest/patched/gui/pick.hpp ]]; then
    readonly_bind "$dest/patched/gui" "$src/bootable/recovery/gui"
else
    readonly_bind "$dest/patched/gui/gui.cpp" "$src/bootable/recovery/gui/gui.cpp"
fi
if [[ -e $dest/patched/gui/action.cpp && ! -e $dest/patched/gui/pick.hpp ]]; then
    for file in action.cpp objects.hpp yudi-once.hpp; do
        readonly_bind "$dest/patched/gui/$file" "$src/bootable/recovery/gui/$file"
    done
fi
cd "$src"
exec unshare --map-user="$4" --map-group="$5" -- env -i HOME="$dest/home" USER="$(getent passwd "$4" | cut -d: -f1)" \
    PATH=/usr/local/bin:/usr/bin:/bin SHELL=/bin/bash LC_ALL=C.UTF-8 TERM=dumb GIT_CEILING_DIRECTORIES="$orig" \
    bash -euo pipefail -s -- "$dest" <<'BUILD'
[[ $UID != 0 ]]
dest=$1
target=$PWD/out/target/product/yudi/obj/EXECUTABLES/recovery_intermediates/recovery
nj=(prebuilts/build-tools/linux-x86/bin/ninja -j6 -o usesphonyoutputs=yes -f "$PWD/out/combined-twrp_yudi.ninja")
"${nj[@]}" -n -d explain "$target" > "$dest/plan.log" 2> "$dest/reasons.log"
wc -l "$dest/plan.log"
tail -4 "$dest/plan.log"
grep -Fq 'libfoxui clang++ gui.cpp' "$dest/plan.log"
grep -Fq 'recovery <= bootable/recovery/partitionmanager.cpp' "$dest/plan.log"
"${nj[@]}" "$target" > "$dest/build.log" 2>&1 || { tail -15 "$dest/build.log" >&2; exit 1; }
install -m 0755 "$target" "$dest/recovery"
BUILD
MOUNT
    grep -Fq 'libfoxui clang++ gui.cpp' "$d/build.log"
    grep -Fq 'recovery <= bootable/recovery/partitionmanager.cpp' "$d/build.log"
    if [[ $pass == history ]]; then
        grep -Fq 'libfoxui clang++ action.cpp' "$d/build.log"
        for symbol in 'YUDI_REC1' 'yudiStatus' '.recovery-result' 'yudiRestore' 'restore-reviewed'; do grep -aFq "$symbol" "$d/recovery"; done
        extra=()
        if [[ $files == 1 ]]; then
            for unit in pages text fileselector; do
                grep -Fq "libfoxui clang++ $unit.cpp" "$d/build.log"
            done
            grep -aFq 'yudi_pick_review' "$d/recovery"
            grep -aFq '/system/bin/yudi-files' "$d/recovery"
            extra+=(menu/file-menu.patch)
            if [[ $approve == 1 ]]; then
                grep -aFq 'yudi_wifi_review' "$d/recovery"
                grep -aFq 'allow-once' "$d/recovery"
                extra+=(menu/wifi-menu.patch menu/gui/yudi-approve.hpp)
                if [[ $combined == 1 ]]; then
                    for symbol in yudi_combined_review combined_scan combined_previous combined_next combined_accept; do
                        grep -aFq "$symbol" "$d/recovery"
                    done
                    extra+=(menu/combined-menu.patch)
                    if [[ $onboard == 1 ]]; then
                        for symbol in yudi_onboard_review onboard_accept Yudi-Exchange.zip yudi-file-first; do
                            grep -aFq "$symbol" "$d/recovery"
                        done
                        extra+=(menu/onboard-menu.patch)
                        if [[ -n $dual ]]; then
                            for token in yudi_switch_review switch_scan switch_confirm switch-check switch-run; do
                                grep -aFq "$token" "$d/recovery"
                            done
                            extra+=(menu/switch-menu.patch)
                        fi
                    fi
                fi
            fi
        fi
        (cd "$out" && sha256sum history/recovery kit.sha256 "${extra[@]}" > history.sha256)
    fi
    sha256sum "$d/recovery"
    if [[ $pass == control ]]; then
        cmp "$prod/$exe" "$d/recovery"
    else
        ! cmp -s "$prod/$exe" "$d/recovery" || exit 1
        grep -aqF 'YUDI_RECOVERY_MTP=' "$d/recovery"
    fi
done
