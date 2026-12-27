#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Reuse the completed yudi R12 build only for the menu XML and display binary.
# A changed recovery executable, theme or launcher requires a full source build.
set -euo pipefail
[[ $# == 3 ]] || { echo "usage: bash repack-panel.sh FOX16 ORIGINAL_BUILD out/NEW_DIR" >&2; exit 2; }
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
mkdir "$out"
python3 -B "$here/recovery-kit.py" --fox "$base/bootable/recovery" \
    --device "$base/device/xiaomi/yudi" --vold "$base/system/vold" --output "$out/kit"
check 4161ff3e2ee3ee4f54f9fa88e97bdf28361cdeb49376552f349a9d461a057251 "$out/kit/yudi-orangefox-once.patch"
cmp "$orig/kit/REVISIONS" "$out/kit/REVISIONS"
cmp "$orig/kit/yudi-device-menu.patch" "$out/kit/yudi-device-menu.patch"
tmp=$(mktemp -d "$out/work-XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
python3 -B "$mk/unpack_bootimg.py" --boot_img "$prod/recovery.img" --out "$tmp/original"
# Reject a stale or edited product tree. Build from a private copy.
cp -a "$prod/recovery/root" "$tmp/root"
"$bin/mkbootfs" "$tmp/root" | cmp - <(lz4 -dc "$tmp/original/ramdisk")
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
panel=system/bin/yudi-native-display
install -m 0755 "$out/kit/device/xiaomi/yudi/recovery/root/$panel" "$tmp/root/$panel"
python3 -B "$here/check-ramdisk.py" "$out/kit" "$tmp/root"
"$bin/mkbootfs" "$tmp/root" | nice -n 12 "$bin/lz4" -l -12 --favor-decSpeed > "$tmp/ramdisk"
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
"$bin/mkbootfs" "$tmp/root" | cmp - <(lz4 -dc "$tmp/check/ramdisk")
mv "$tmp/recovery.img" "$out/recovery.img"
(cd "$out" && sha256sum recovery.img kit/SHA256SUMS | tee SHA256SUMS)
