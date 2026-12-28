#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Reuse the completed yudi R12 build for the menu XML and display binary.
# The old MTP pair and history-capable recovery have distinct provenance.
# Never use the two-pass MTP executable to serve the new menu.
set -euo pipefail
# Nested panel builds parse the English readelf Machine field. Keep UTF-8
# for the Chinese menu sources, independent of the workstation locale.
export LC_ALL=C.UTF-8
[[ $# == 3 || ( $# == 5 && ( $4 == --idle-mtp || $4 == --history ) ) ]] || { echo "usage: bash repack-panel.sh FOX16 ORIGINAL_BUILD out/NEW_DIR [--idle-mtp RELINK_DIR | --history HISTORY_DIR]" >&2; exit 2; }
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(cd "$here/../.." && pwd -P)
base=$(realpath -e "$1")
orig=$(realpath -e "$2")
out=$(realpath -m "$3")
[[ $UID != 0 && $out == "$repo"/out/* && $out != "$orig"/* && $out != "$base"/* ]]
[[ ! -e $out && ! -L $out ]]
umask 022
prod=$orig/objects/target/product/yudi
bin=$orig/objects/host/linux-x86/bin
avb=$base/external/avb
mk=$base/system/tools/mkbootimg
key=$avb/test/data/testkey_rsa4096.pem
check() { printf '%s  %s\n' "$1" "$2" | sha256sum --check --strict; }
check 3e2f3551a8ae2f7a41ca27b5605bca57ce243218c65ee5fd6436092c6b90a13b "$prod/recovery.img"
check 3f882128c37db0c71c81e8a9cca92387c012cab722507bce441460ea1e5279b2 "$orig/kit/yudi-orangefox-once.patch"
extra=()
history=0
files=${YUDI_REC_FILES:-0}
approve=${YUDI_REC_APPROVE:-0}
[[ $approve == 0 || ( $approve == 1 && $files == 1 ) ]]
combined=${YUDI_REC_JOINT_MENU:-0}
[[ $combined == 0 || ( $combined == 1 && $approve == 1 ) ]]
onboard=${YUDI_REC_ONBOARD:-0}
[[ $onboard == 0 || ( $onboard == 1 && $combined == 1 ) ]]
[[ $files == 0 || ( $files == 1 && ${4:-} == --history && -n ${YUDI_REC_KIT:-} ) ]]
if [[ $files == 1 ]]; then
    files_kit=$(realpath -e "$YUDI_REC_KIT")
    (cd "$files_kit" && sha256sum -c --quiet --strict SHA256SUMS)
fi
if [[ ${4:-} == --history ]]; then history=1; fi
dual=${YUDI_REC_SWITCH_DIR:-}
if [[ -n $dual ]]; then
    [[ $history == 1 && $onboard == 1 ]]
    YUDI_REC_SWITCH_DIR=$(realpath -e "$dual")
    export YUDI_REC_SWITCH_DIR
fi
wake_input=${YUDI_REC_WAKE_INPUT:-0}
[[ $wake_input == 0 || ( $wake_input == 1 && $history == 1 &&
    ${YUDI_REC_ACCESSIBILITY:-0} == 1 && ${YUDI_REC_PEN:-0} == 1 &&
    ${YUDI_REC_KEYBOARD:-0} == 1 && ${YUDI_REC_AUDIO:-0} == 0 ) ]]
if [[ $# == 5 ]]; then
    relink=$(realpath -e "$5")
    [[ $relink == "$repo"/out/* ]]
    extra+=(--idle-mtp)
fi
mkdir "$out"
tmp=$(mktemp -d "$out/work-XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
python3 -B "$here/recovery-kit.py" --fox "$base/bootable/recovery" \
    --device "$base/device/xiaomi/yudi" --vold "$base/system/vold" --output "$out/kit" "${extra[@]}"
cmp "$orig/kit/REVISIONS" "$out/kit/REVISIONS"
if [[ $history == 1 ]]; then
    (cd "$relink" && sha256sum -c --strict history.sha256)
    # A plain link is usable with the guided build only if we can reproduce
    # its entire original kit. The shortcut affects the independent ELF and
    # the three XML resources. Linked sources are compared below as well.
    if [[ ${YUDI_REC_ACCESSIBILITY:-0} == 1 ]] && ! cmp -s "$relink/kit.sha256" "$out/kit/SHA256SUMS"; then
        YUDI_REC_ACCESSIBILITY=0 python3 -B "$here/recovery-kit.py" --fox "$base/bootable/recovery" \
            --device "$base/device/xiaomi/yudi" --vold "$base/system/vold" --output "$tmp/plain" --idle-mtp
        cmp "$relink/kit.sha256" "$tmp/plain/SHA256SUMS"
        python3 -B - "$tmp/plain" "$out/kit" "$here" <<'PYACCESS'
from pathlib import Path
import runpy, sys
plain, guided, here = map(Path, sys.argv[1:])
base = runpy.run_path(str(here/'recovery-kit.py'))
panel = base['RAMDISK']/'yudi-native-display'
patch = base['MENU']['PATCH']
if ((guided/patch).read_bytes() != (plain/patch).read_bytes() + (here/'first-use.patch').read_bytes()
        or (guided/panel).read_bytes() == (plain/panel).read_bytes()):
    raise SystemExit('Unexpected recovery input for shortcut')
print('REC accessibility: original link matched, checking first-use theme')
PYACCESS
    else
        cmp "$relink/kit.sha256" "$out/kit/SHA256SUMS"
    fi
    (cd "$orig" && sha256sum --quiet -c inputs.sha256)
else
    check 4161ff3e2ee3ee4f54f9fa88e97bdf28361cdeb49376552f349a9d461a057251 "$out/kit/yudi-orangefox-once.patch"
    cmp "$orig/kit/yudi-device-menu.patch" "$out/kit/yudi-device-menu.patch"
fi
python3 -B "$mk/unpack_bootimg.py" --boot_img "$prod/recovery.img" --out "$tmp/original"
# Reject a stale or edited product tree. Build from a private copy.
cp -a "$prod/recovery/root" "$tmp/root"
"$bin/mkbootfs" "$tmp/root" | cmp - <(lz4 -dc "$tmp/original/ramdisk")
if [[ $history == 1 ]]; then
    python3 -B - "$here" "$orig/inputs" "$out/kit" "$relink" "$tmp" <<'PY'
from pathlib import Path
import runpy, sys
here, src, kit, link, tmp = map(Path, sys.argv[1:])
r = runpy.run_path(str(here / 'recovery-kit.py'))
new = tmp/'menu'
fox = src/'bootable/recovery'
patch = r['device_patches'](src/'device/xiaomi/yudi', fox, src/'system/vold', new,
                            (kit/r['MENU']['PATCH']).read_bytes(), (kit/'idle-mtp.patch').read_bytes())
if patch != (kit/'yudi-device-menu.patch').read_bytes():
    raise ValueError('Unexpected device theme')
import os
extra=()
if os.environ.get('YUDI_REC_FILES','0')=='1':
    picker = runpy.run_path(str(here/'files/menu-overlay.py'))
    picker['overlay'](fox,new)
    extra=tuple('gui/'+n for n in picker['EXTRA'])
    if os.environ.get('YUDI_REC_APPROVE','0')=='1':
        page=runpy.run_path(str(here/'wifi/approve/overlay.py'))
        both=os.environ.get('YUDI_REC_JOINT_MENU','0')=='1'
        first=os.environ.get('YUDI_REC_ONBOARD','0')=='1'
        page['apply'](new,both,first)
        entry=link/'menu'/page['ONBOARD']
        if first != entry.exists() or (first and entry.read_bytes()!=(new/page['ONBOARD']).read_bytes()):
            raise ValueError('Wrong first fetch build')
        patch_file=link/'menu'/page['COMBINED']
        if both != patch_file.exists() or (both and patch_file.read_bytes()!=(new/page['COMBINED']).read_bytes()):
            raise ValueError('Wrong combined menu build')
        extra+=(page['HEADER'],)
        if (new/page['MENU']).read_bytes()!=(link/'menu'/page['MENU']).read_bytes():
            raise ValueError('Wrong wireless menu build')
    elif (link/'menu/wifi-menu.patch').exists():
        raise ValueError('Wireless menu needs explicit approval option')
    duo=os.environ.get('YUDI_REC_SWITCH_DIR')
    switch_patch=link/'menu/switch-menu.patch'
    if bool(duo)!=switch_patch.exists():
        raise ValueError('Use the same wireless switch option as the menu build')
    if duo:
        runpy.run_path(str(here/'wifi/switch/menu/release.py'))['overlay'](Path(duo),new)
        if switch_patch.read_bytes()!=(new/'switch-menu.patch').read_bytes():
            raise ValueError('Wrong dual hotspot menu')
    if (new/'file-menu.patch').read_bytes()!=(link/'menu/file-menu.patch').read_bytes():
        raise ValueError('Wrong file menu build')
elif (link/'menu/file-menu.patch').exists() or (link/'history/patched/gui/pick.hpp').exists():
    raise ValueError('File menu build needs matched file exchange kit')
for rel in ('gui/gui.cpp', 'gui/action.cpp', 'gui/objects.hpp', 'gui/yudi-once.hpp',
            'partitions.hpp', 'partitionmanager.cpp', *extra):
    if (new/rel).read_bytes() != (link/'history/patched'/rel).read_bytes():
        raise ValueError('Mismatch in linked source ' + rel)
lang = 'recovery/root/twres/languages/zh_CN.xml'
for dest, old, updated in (
        ('pages/reboot.xml', fox/r['MENU']['FILES'][1], new/r['MENU']['FILES'][1]),
        ('languages/en.xml', fox/r['MENU']['FILES'][2], new/r['MENU']['FILES'][2]),
        ('languages/zh_CN.xml', src/'device/xiaomi/yudi'/lang, new/lang)):
    file = tmp/'root/twres'/dest
    if file.is_symlink() or file.read_bytes() != old.read_bytes():
        raise ValueError('Unexpected installed version of ' + dest)
    file.write_bytes(updated.read_bytes())
PY
    for name in libtar libtwrpmtp-ffs; do
        rel=target/product/yudi/obj/SHARED_LIBRARIES/${name}_intermediates/$name.so
        if [[ -e $relink/history/objects/$rel ]]; then
            cmp "$orig/objects/$rel" "$relink/history/objects/$rel"
        fi
    done
    bin_dir=device/xiaomi/yudi/recovery/root/system/bin
    for f in yudi-launch.sh yudi-stop.sh yudi-frames.sh; do
        cmp "$tmp/root/system/bin/$f" "$out/kit/$bin_dir/$f"
    done
    install -m 0755 "$relink/history/recovery" "$tmp/root/system/bin/recovery"
    for f in yudi-recovery.sh yudi-select.sh yudi-storage.sh; do
        install -m 0755 "$out/kit/$bin_dir/$f" "$tmp/root/system/bin/$f"
    done
else
python3 -B - "$here" "$tmp" "$base" <<'PY'
from pathlib import Path
import runpy, sys
here, tmp, base = map(Path, sys.argv[1:])
m = runpy.run_path(str(here / 'prepare.py'))
m['replay'](base / 'bootable/recovery', tmp / 'menu', m['source_patch']())
xml = tmp / 'root/twres/pages/reboot.xml'
new = (tmp / 'menu' / m['FILES'][1]).read_bytes()
old = new
for mode in (b'native', b'probe', b'desktop'):
    key = b'\t' * 5 + b'<action function="page">yudi_' + mode + b'</action>'
    pair = b'\t' * 5 + b'<action function="overlay"/>\n' + key
    if new.count(pair) != 1:
        raise ValueError('Unexpected reboot menu')
    old = old.replace(pair, key)
if xml.is_symlink() or xml.read_bytes() != old:
    raise ValueError('Unexpected original ramdisk theme')
xml.write_bytes(new)
PY
fi
# Reuse the matched GUI and change only the separate input executable.
if [[ $wake_input == 1 ]]; then
    python3 -IB "$here/input-resume/guided.py" "$out/kit"
fi
if [[ -n $dual ]]; then
    python3 -IB "$here/wifi/switch/menu/release.py" launcher "$YUDI_REC_SWITCH_DIR" "$out/kit"
    install -m 0755 "$out/kit/$bin_dir/yudi-recovery.sh" "$tmp/root/system/bin/yudi-recovery.sh"
    cmp "$files_kit/rec-files/Yudi-Exchange.zip" "$YUDI_REC_SWITCH_DIR/system/bin/yudi-files/Yudi-Exchange.zip"
fi
panel=system/bin/yudi-native-display
install -m 0755 "$out/kit/device/xiaomi/yudi/recovery/root/$panel" "$tmp/root/$panel"
if [[ $# == 5 && $history == 0 ]]; then
    recovery=system/bin/recovery
    cmp "$tmp/root/$recovery" "$relink/control/recovery"
    # Compare the entire staged control ramdisk with dual-touch before
    # swapping its only allowed delta, the recovery executable.
    control=$("$bin/mkbootfs" "$tmp/root" | sha256sum)
    [[ ${control%% *} == f5a34b1e3a0189138dc7639c773411960372115a502d8df700dfda5b86abb605 ]]
    mkdir -p "$tmp/expected/gui"
    for file in gui/gui.cpp partitions.hpp partitionmanager.cpp; do
        cp "$orig/inputs/bootable/recovery/$file" "$tmp/expected/$file"
    done
    (cd "$tmp/expected" && git apply --no-index --whitespace=error "$out/kit/idle-mtp.patch")
    diff -r "$tmp/expected" "$relink/idle/patched"
    for name in libtar libtwrpmtp-ffs; do
        rel=target/product/yudi/obj/SHARED_LIBRARIES/${name}_intermediates/$name.so
        for pass in control idle; do
            if [[ -e $relink/$pass/objects/$rel ]]; then
                cmp "$orig/objects/$rel" "$relink/$pass/objects/$rel"
            fi
        done
    done
    install -m 0755 "$relink/idle/recovery" "$tmp/root/$recovery"
    grep -aqF '/sys/class/power_supply/usb/online' "$tmp/root/$recovery"
    grep -aqF '/sys/class/typec/port0-partner' "$tmp/root/$recovery"
    check 4ceae00df2802c3d5002ee7357a04d45fb94e03944b8d5aebf09ca3fb5418a02 "$tmp/root/$panel"
    sha256sum "$tmp/root/$recovery"
fi
if [[ $files == 1 ]]; then
    python3 -IB "$here/rec-files.py" "$files_kit" --ramdisk "$tmp/root"
    if [[ $onboard == 1 ]]; then
        python3 -IB "$here/files/onboard/kit.py" "$files_kit" --ramdisk "$tmp/root"
    fi
    if [[ $approve == 1 ]]; then
        install -m 0755 "$files_kit/rec-wlan/yudi-wifi-offers" "$tmp/root/system/bin/yudi-wifi-offers"
    fi
fi
python3 -B "$here/check-ramdisk.py" "$out/kit" "$tmp/root"
bootfs=("$bin/mkbootfs")
if [[ $onboard == 1 ]]; then
    # mkbootfs applies system/bin/* after chmod. Supply one fs_config_files
    # record, keeping its built-in ownership and mode policy for all other paths.
    python3 -IB - "$tmp/config/system/etc/fs_config_files" <<'CONFIG'
from pathlib import Path
import struct,sys
path=Path(sys.argv[1])
path.parent.mkdir(parents=True)
name=b'system/bin/yudi-files/Yudi-Exchange.zip'
length=(16+len(name)+1+7)&~7
with path.open('xb') as f:
    f.write(struct.pack('<HHHHQ',length,0o644,0,0,0)+name.ljust(length-16,b'\0'))
CONFIG
    bootfs+=(-d "$tmp/config")
fi
"${bootfs[@]}" "$tmp/root" | nice -n 12 "$bin/lz4" -l -12 --favor-decSpeed > "$tmp/ramdisk"
python3 -B "$mk/mkbootimg.py" --ramdisk "$tmp/ramdisk" --pagesize 4096 \
    --header_version 4 --os_version 12.0.0 --os_patch_level 2025-09 --output "$tmp/recovery.img"
# Replay the experiment's AVB settings, including its public test-key salt.
python3 -B "$avb/avbtool.py" add_hash_footer --image "$tmp/recovery.img" \
    --partition_size 104857600 --partition_name recovery --algorithm SHA256_RSA4096 \
    --key "$key" --salt e9c94d79da8a313f027d5862163a7645929c04dbd2b6d7d91c9147aed15e6be8 \
    --prop "com.android.build.recovery.fingerprint:$(cat "$prod/build_fingerprint.txt")" \
    --prop com.android.build.boot.os_version:16 --prop com.android.build.boot.security_patch:2026-08-01 \
    --rollback_index 1
info() {
    python3 -B "$avb/avbtool.py" info_image --image "$1" |
        grep -vE 'Original image size|VBMeta offset|Image Size:|Salt:|Digest:'
}
info "$prod/recovery.img" > "$tmp/old.info"
info "$tmp/recovery.img" > "$tmp/new.info"
cmp "$tmp/old.info" "$tmp/new.info"
python3 -B "$avb/avbtool.py" verify_image --image "$tmp/recovery.img" --key "$key"
python3 -B -c 'import pathlib,runpy,sys; runpy.run_path(sys.argv[1])["check_image"](pathlib.Path(sys.argv[2]))' \
    "$here/check-ramdisk.py" "$tmp/recovery.img"
python3 -B "$mk/unpack_bootimg.py" --boot_img "$tmp/recovery.img" --out "$tmp/check"
"${bootfs[@]}" "$tmp/root" | cmp - <(lz4 -dc "$tmp/check/ramdisk")
mv "$tmp/recovery.img" "$out/recovery.img"
artifacts=(recovery.img kit/SHA256SUMS)
if [[ $history == 1 ]]; then
    (cd "$tmp/root" && sha256sum system/bin/{recovery,yudi-native-display,yudi-recovery.sh,yudi-select.sh,yudi-storage.sh,yudi-launch.sh,yudi-stop.sh,yudi-frames.sh} \
        twres/pages/reboot.xml twres/languages/{en,zh_CN}.xml) > "$out/ramdisk.sha256"
    if [[ $files == 1 ]]; then
        (cd "$tmp/root" && sha256sum system/bin/yudi-files/{ld-linux-aarch64.so.1,libc.so.6,libcrypto.so.3,yudi-file-picked}) >>"$out/ramdisk.sha256"
    fi
    if [[ $approve == 1 ]]; then
        (cd "$tmp/root" && sha256sum system/bin/yudi-wifi-offers) >>"$out/ramdisk.sha256"
    fi
    if [[ $onboard == 1 ]]; then
        (cd "$tmp/root" && sha256sum system/bin/yudi-files/{yudi-file-first,Yudi-Exchange.zip}) >>"$out/ramdisk.sha256"
    fi
    artifacts+=(ramdisk.sha256)
fi
(cd "$out" && sha256sum "${artifacts[@]}" | tee SHA256SUMS)
