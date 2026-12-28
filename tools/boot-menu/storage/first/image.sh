#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Offline OrangeFox test-key build. No device access or image activation.
set -euo pipefail
umask 077
export LC_ALL=C.UTF-8
[[ $# == 5 || ( $# == 6 && ${6:-} == --boot-window ) ]] || { echo 'usage: image.sh FOX16 OBJECTS ORIGINAL_IMAGE_DIR CANDIDATE NEW_OUTPUT [--boot-window]' >&2; exit 2; }
here=$(cd "$(dirname "$0")/../.." && pwd -P)
root=$(realpath -e "$here/../..")
orig=$(realpath -e "$3")
candidate=$(realpath -e "$4")
out=$(realpath -m "$5")
[[ ! -e $5 && ! -L $5 && $out == "$root"/out/* && $out != "$orig"/* && $out != "$candidate"/* ]]
base=$(realpath -e "$1")
avb=$base/external/avb
mk=$base/system/tools/mkbootimg
key=$avb/test/data/testkey_rsa4096.pem
obj=$(realpath -e "$2")
bin=$obj/host/linux-x86/bin
prod=$obj/target/product/yudi
check() { printf '%s  %s\n' "$1" "$2" | sha256sum -c --strict --quiet; }
check faa01f73468c27956d2994df5ead6428968447aa4fb87778f0f07f17b239266f "$here/repack-panel.sh"
check e5a664a38db623da00f080219bc0ee60a640a9dc4a872803616fae4938ac749b "$avb/avbtool.py"
check 37d84b3d162e0bc62e36c1f4e1c63c85ea0caa9f29be023eb2f8efe006ad948c "$mk/mkbootimg.py"
check a9d260978a63bd06a24b6347e7dee8a28ff96639793caea15dff6aa491316308 "$mk/unpack_bootimg.py"
check 0ac536a55233f8ad15e7bf136963ca6b9d3e217f993b8897aed9baaaeec348a9 "$bin/lz4"
check dc9c5465a24acab38e10fefa95231d57cd85ecbb49cecb0035d8fd311fa80236 "$prod/build_fingerprint.txt"
check 917d5ad61f904a21f902dcd685fcbb43ed2d81d9385a4bd9cca997d8570d9b83 "$orig/recovery.img"
check 9eeca0d0f37f37fbad10d4a6b4e820dbf9c2877abfdcc9ee78507254eefbfb3c "$orig/kit/SHA256SUMS"
check 670b545b19b6e283adc65fe73063c4ab59db85839667bb4e8279cdd7cd9c2ace "$candidate/ramdisk.cpio"
check e6e872c50acbc3fea03ad8a2d6058a17cfb46ff5ca3d75aec3e719710d5d3635 "$candidate/ramdisk.sha256"
tmp=$(mktemp -d "$(dirname "$out")/.first-image.XXXXXXXX")
trap 'python3 -IB -c "import shutil,sys;shutil.rmtree(sys.argv[1])" "$tmp"' EXIT
export TMPDIR=$tmp
check 0f8af97e85bb929ec9175c14d568290398f38caa1349e8c96c92cea513f60444 "$candidate/installer/SHA256SUMS"
python3 -IB - "$root/tools/prepare-kit.py" "$candidate/installer" <<'VERIFY'
import runpy,sys
from pathlib import Path
runpy.run_path(sys.argv[1])['verify'](Path(sys.argv[2]))
VERIFY
python3 -B "$avb/avbtool.py" verify_image --image "$orig/recovery.img" --key "$key"
cpio=$candidate/ramdisk.cpio
if [[ ${6:-} == --boot-window ]]; then
  python3 -IB "$here/memory/window/project.py" "$cpio" "$bin/host_init_verifier" "$tmp/window.cpio"
  cpio=$tmp/window.cpio
  check 7a7be4257435ca7b0bfaf7fb6f8fd9e0f5fce1f487db3298f833ce750c164a05 "$cpio"
fi
nice -n 15 "$bin/lz4" -l -12 --favor-decSpeed < "$cpio" > "$tmp/ramdisk"
# Replay the digest-pinned upstream build commands and public test-key policy.
# Compare against the current 917d5ad6 recovery, including the original salt.
sed -n '256,275p' "$here/repack-panel.sh" |
  sed 's|"$prod/recovery.img"|"$orig/recovery.img"|; s/Size:\x7cSalt:\x7cDigest:/Size:\x7cDigest:/' > "$tmp/build.sh"
source "$tmp/build.sh"
lz4 -dc "$tmp/check/ramdisk" | cmp - "$cpio"
mkdir "$tmp/image"
cp -R "$orig/kit" "$tmp/image/"
cp "$candidate/ramdisk.sha256" "$tmp/image/"
mv "$tmp/recovery.img" "$tmp/image/"
(cd "$tmp/image" && sha256sum recovery.img kit/SHA256SUMS ramdisk.sha256 | tee SHA256SUMS)
python3 -IB - "$candidate/installer/rec/tools/boot-menu/input-pair.py" "$tmp/image" <<'PY'
from pathlib import Path
import runpy,sys
pair=runpy.run_path(sys.argv[1])
sha,ram=pair['check_image'](Path(sys.argv[2]))
print('YUDI_WATCH_IMAGE_OK',sha,len(ram))
PY
[[ ! -e $out && ! -L $out ]]
mv -T "$tmp/image" "$out"
