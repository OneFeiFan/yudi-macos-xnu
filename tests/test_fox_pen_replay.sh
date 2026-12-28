#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# No device, network, KC changes or deployment. Run from the project root.
set -euo pipefail
ulimit -c 0
if [[ ${1:-} == --link-kc ]]; then
    # Reuse a verified arm64e object. No host replay, compiler or modified kit.
    [[ $# == 3 ]] || { echo "usage: $0 --link-kc XnuInput.o EXPECTED_SHA256" >&2; exit 2; }
    : "${KIT_KERNEL:?Set KIT_KERNEL to the original kit/kernel directory}"
    : "${STOCK_KC:?Set STOCK_KC to the paired uncompressed stock KC}"
    : "${BASE_KC:?Set BASE_KC to the unchanged complete hosted collection}"
    umask 077
    mkdir -p out/rec-pen-1228
    out=$(mktemp -d out/rec-pen-1228/pen-kc.XXXXXXXX)
    printf 'PEN-2 KC output %s\n' "$out"
    TMPDIR="$PWD/$out" python3 -B - "$KIT_KERNEL" "$STOCK_KC" "$BASE_KC" "$out" "$2" "$3" <<'PY'
import hashlib
import json
import plistlib
import runpy
import struct
import subprocess
import sys
from pathlib import Path

kit, stock, base, out, obj = [Path(p).resolve(strict=True) for p in sys.argv[1:6]]
def require(ok, reason):
    if not ok:
        raise SystemExit('PEN-2: ' + reason)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def manifest(path):
    entries = {}
    for line in path.read_text().splitlines():
        digest, name = line.split('  ', 1)
        require(name not in entries, 'duplicate manifest entry')
        entries[name] = digest
    return entries

expected = manifest(kit.parent/'SHA256SUMS')['./kernel/SHA256SUMS']
require(sha(kit/'SHA256SUMS') == expected, 'kernel manifest differs from kit')
files = manifest(kit/'SHA256SUMS')
def check_inputs():
    for name, digest in files.items():
        path = kit/name
        require(path.resolve().is_relative_to(kit) and sha(path) == digest, 'changed input ' + name)
    require(sha(obj) == sys.argv[6], 'wrong XnuInput object digest')

check_inputs()
meta = json.loads((kit/'kernel.json').read_text())
drivers = ['XnuCPU', 'XnuCpuMetal', 'XnuDisk', 'XnuDisplay', 'XnuDrm', 'XnuEAN', 'XnuEthernet', 'XnuInput']
require(meta['drivers'] == drivers and meta['memory_profile'] == 'fki-loans-v1', 'unsupported profile')
require(sha(stock) == meta['stock_sha256'] and sha(base) == meta['result_sha256'], 'unmatched KC pair')
require(kit not in out.parents and out.parent == Path('out/rec-pen-1228').resolve(), 'unexpected destination')
require(obj.name == 'XnuInput.o', 'expected XnuInput.o')
inputs = runpy.run_path('tools/boot-menu/wifi/build-scan-kc.py')
receipt = json.loads(obj.with_suffix('.build.json').read_text())
require(receipt == inputs['input_receipt'](obj), 'object built from different input sources')
# Keep a relocatable pair. The linker uses an absolute path during this call,
# but later packaging only reads the co-located object and its evidence.
staged = out/'XnuInput.o'
staged.write_bytes(obj.read_bytes())
require(sha(staged) == sys.argv[6], 'changed staged input')
obj = staged
data = obj.read_bytes()
magic, cpu, sub, kind = struct.unpack_from('<4I', data)
require((magic, cpu, sub & 0xffffff, kind) == (0xfeedfacf, 0x100000c, 2, 1), 'need an arm64e object')
markers = (b'xnulinux Pen\0', bytes.fromhex('050d0902a1010920a10009420944095a0932'))
require(all(m in data for m in markers), 'pen descriptor missing')
original = {}
for name in drivers:
    recipe = json.loads((kit/'drivers'/(name+'.json')).read_text())
    path = 'out/x12377/native-kexts/' + name + '/'
    require(recipe['objects'] == path+'objects.json', 'unexpected object list ' + name)
    object_path = path+name+'.o'
    require(json.loads((kit/recipe['objects']).read_text()) == [object_path], 'unexpected inputs ' + name)
    original[name] = files['./'+object_path]
require(original['XnuInput'] != sys.argv[6], 'the supplied object is the baseline input driver')
require(recipe == json.loads(Path('source/xnulinux/kexts/XnuInput/XnuInput.json').read_text()),
        'mismatched XnuInput recipe')
(out/'objects.json').write_text(json.dumps([str(obj)])+'\n')
recipe['objects'] = str(out/'objects.json')
(out/'pen.json').write_text(json.dumps(recipe, indent=2)+'\n')
kc = out/'kc.bin'
descriptions = [kit/'drivers'/(n+'.json') for n in drivers[:-1]] + [out/'pen.json']
def run(log, args):
    with (out/log).open('x') as f:
        rc = subprocess.run([sys.executable, '-B', *args], cwd=kit, stdout=f, stderr=subprocess.STDOUT).returncode
    require(rc == 0, log + ' failed\n' + (out/log).read_text()[-1600:])

run('link.log', ['scripts/kc-build.py', stock, 'kernel-k27.macho', kc, '--keep', *meta['keep'],
                 '--native', *descriptions])
run('verify.log', ['scripts/verify-hosted-kc.py', kc, '--fki-extents', '--fki-loans'])
check_inputs()
check = json.loads((out/'verify.log').read_text())
require(check['kc_sha256'] == sha(kc) and check['architecture'] == 'arm64e', 'unverified output')
Parser = runpy.run_path(str(kit/'scripts/fileset_kc.py'))['Kernelcache']
before, after = Parser(base.read_bytes()), Parser(kc.read_bytes())
require(list(before.entries) == list(after.entries), 'fileset identity/order changed')

def registrations(image):
    section = next(s for s in image.segments if s['name']=='__PRELINK_INFO')['sections'][0]
    at = image.file_offset(section['va'], section['size'])
    xml = image.data[at:at+section['size']].split(b'\0', 1)[0]
    entries = plistlib.loads(xml)['_PrelinkInfoDictionary']
    return {p['CFBundleIdentifier']:p for p in entries if 'CFBundleIdentifier' in p}

def segments(image, bundle):
    # __LINKEDIT belongs to the whole fileset. Compare each driver's own regions.
    return {s['name']:image.data[s['fileoff']:s['fileoff']+s['filesize']]
            for s in image.macho(bundle)['segments'] if s['name']!='__LINKEDIT'}

old, new = registrations(before), registrations(after)
preserved = {}
for name in drivers:
    bundle = 'org.xnulinux.driver.'+name
    a,b = segments(before,bundle), segments(after,bundle)
    require(old[bundle]['IOKitPersonalities'] == new[bundle]['IOKitPersonalities'], 'personality changed '+name)
    if name == 'XnuInput':
        require(a['__TEXT_EXEC'] != b['__TEXT_EXEC'] and all(m in b['__TEXT'] and m not in a['__TEXT']
                for m in markers), 'pen code or descriptor absent')
        continue
    require(old[bundle] == new[bundle], 'registration changed '+name)
    require(set(a) == set(b) and all(a[k] == b[k] for k in a), 'driver regions changed '+name+
            ' ' + str([k for k in a if a[k] != b.get(k)]))
    preserved[name] = {k:hashlib.sha256(data).hexdigest() for k,data in b.items()}

summary = dict(kit_manifest=expected, verified_inputs=len(files), stock=meta['stock_sha256'],
               baseline=meta['result_sha256'], kc=check['kc_sha256'], entries=len(after.entries),
               memory=meta['memory_profile'], baseline_objects=original, pen_object=sys.argv[6],
               unchanged_drivers=preserved, pen_descriptor=True, input_build=receipt, installed=False)
(out/'evidence.json').write_text(json.dumps(summary,indent=2)+'\n')
print('PEN-2 KC PASS',summary['kc'],'entries',len(after.entries),'unchanged',len(preserved))
PY
    exit 0
fi
if [[ $# -ne 0 && ( $# -ne 1 || ( $1 != --all-inputs && $1 != --build-input ) ) ]]; then
    echo "Usage: $0 [--all-inputs|--build-input]" >&2
    exit 2
fi
if [[ ${1:-} == --build-input ]]; then
    : "${DVM_TREE:?Set DVM_TREE to the prepared SDK tree}"
else
    : "${ANLAND_REPO:?Set ANLAND_REPO to a local checkout or bare repository}"
fi
rev=c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d
bridge=source/graphics/display-bridge
common=vendor/anland/common
mkdir -p out/rec-pen-1228
out=$(mktemp -d out/rec-pen-1228/replay.XXXXXXXX)
printf 'PEN-2 output %s\n' "$out"
trap 'rm -f "$out/anland_tablet.h" "$out/consumer.o" "$out/replay-input"' EXIT
if [[ ${1:-} != --build-input ]]; then
git -C "$ANLAND_REPO" show "$rev:libdisplay_producer/anland_tablet.h" > "$out/anland_tablet.h"
git -C "$ANLAND_REPO" show "$rev:libdisplay_producer/anland_device.h" | cmp - "$bridge/anland_device.h"
git -C "$ANLAND_REPO" show "$rev:common/protocol.h" | cmp - "$common/protocol.h"
flags=(-Wall -Wextra -Werror -O1 -g -fno-omit-frame-pointer
       -fsanitize=address,undefined -fno-sanitize-recover=all -no-pie)
inc=(-I"$bridge" -I"$out" -I"$common")
if [[ ${1:-} == --all-inputs ]]; then
    replay() {
        gcc -std=gnu11 "${flags[@]}" "${inc[@]}" -Itools/boot-native -I/usr/include/libdrm \
            "$@" -lm -o "$out/replay-input"
        (cd "$out" && ./replay-input) | tee -a "$out/input.log"
    }
    replay tests/test_fox_keyboard.c
    g++ -std=c++14 "${flags[@]}" tests/test_fox_keyboard_release.cpp -o "$out/replay-input"
    "$out/replay-input" | tee -a "$out/input.log"
    replay -DYUDI_REC_KEYBOARD=1 tests/test_fox_keyboard_native.c "$common/socket_utils.c" \
        -Wl,--wrap=ioctl -Wl,--wrap=open
    replay -DYUDI_TEST_ANLAND tests/test_fox_pen.c
    for keyboard in 0 1; do
        replay -DYUDI_REC_PEN=1 -DYUDI_REC_KEYBOARD="$keyboard" tests/test_fox_pen_native.c \
            "$common/socket_utils.c" -Wl,--wrap=ioctl -Wl,--wrap=send
    done
fi
flags+=(-DYUDI_REC_PEN=1)
gcc -std=gnu11 "${flags[@]}" "${inc[@]}" -c tests/test_fox_pen_consumer.c -o "$out/consumer.o"
g++ -std=c++14 "${flags[@]}" tests/test_fox_pen_hid.cpp "$out/consumer.o" -lm -o "$out/test-pen-hid"
"$out/test-pen-hid" | tee "$out/replay.log"

fi

# --build-input only needs the XNU SDK. Other modes also check the host.
if [[ -n ${DVM_TREE:-} ]]; then
    : "${NET_HEADERS:?Set NET_HEADERS to the IONetworkingFamily-188 include directory}"
    objs=()
    if [[ ${1:-} != --build-input ]]; then
        aarch64-linux-gnu-gcc -std=gnu11 -Wall -Wextra -Werror -O2 -pthread -ffunction-sections \
        -DYUDI_REC_PEN=1 "${inc[@]}" -c "$bridge/mac-anland-fixed-shared.c" -o "$out/bridge-aarch64.o"
        objs+=("$out/bridge-aarch64.o")
    fi
    python3 -B - "$DVM_TREE" "$NET_HEADERS" "$out" <<'PY'
from pathlib import Path
import runpy
import sys
tree, net, out = map(lambda path: Path(path).resolve(strict=True), sys.argv[1:])
runpy.run_path('tools/boot-menu/wifi/build-scan-kc.py')['compile_input'](tree, net, out/'kext')
PY
    objs+=("$out/kext/out/x12377/native-kexts/XnuInput/XnuInput.o")
    { file "${objs[@]}"; sha256sum "${objs[@]}"; } | tee "$out/objects.log"
fi
