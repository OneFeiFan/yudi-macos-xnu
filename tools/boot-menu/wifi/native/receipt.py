# SPDX-License-Identifier: MIT
"""Verify one native KC, host, radio, input and REC build, with no legacy kit."""
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1]
ROOT = MENU.parents[1]
KC = 'firmware/kc.bin'
MODULE = 'modules/xnu.ko'
NET = 'rec-wifi/xnu-net'
STATION = ('link.sh', 'lease.sh', 'wpa_supplicant')


def need(ok, what):
    if not ok:
        raise ValueError('native REC: '+what)


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def channel(work):
    stage = runpy.run_path(str(HERE/'stage.py'))
    guest = stage['guest'](work/'guest')
    host = stage['rec'](work/'host')
    abi = sha(guest/'scan-abi.h')
    need(sha(host/'scan-abi.h') == abi, 'guest and REC headers disagree')
    return abi, {n: sha(host/n) for n in ('lease.sh', 'link.sh')}


def check_gpu(entries, base, proof, imports):
    gpu = runpy.run_path(str(ROOT/'tools/gpu-native/build/collection.py'))
    pair = runpy.run_path(str(HERE/'pair.py'))
    need(proof.get('gpu') is True and entries == gpu['entries'](base) | set(pair['NFS']),
         'require YudiGpu and NFS without legacy graphics')
    api = runpy.run_path(str(HERE/'build.py'))['ENTRIES']
    need(set(api) <= set(imports.split()), 'xnu.ko needs all four native GPU imports')


def prepare(work, files, lock):
    linked = work/'linked'
    link = runpy.run_path(str(HERE/'link.py'))
    pair = runpy.run_path(str(HERE/'pair.py'))
    source = runpy.run_path(str(MENU/'cpu-core/preboot.py'))
    folder = files[KC].parent
    proof = read(folder/'pair.json')
    display = runpy.run_path(str(ROOT/'tools/gpu-native/build/collection.py'))
    need(proof.get('display') == dict(inputs=display['display_inputs'](), object=lock['display_object']),
         'unpaired XnuDisplay source or object')
    menu = read(linked/'guest/menu.json')
    digests = lock['files']
    need(proof['base_kc'] == menu['kc'] == pair['linked'](linked)
         and menu['inputs'] == link['inputs']() and proof['objects'] == menu['objects']
         and menu['unchanged_input'] == lock['pen_object'], 'unpaired native objects')
    need(digests[KC] == proof['kc'] and proof['kernel'] == lock['kernel'] == sha(folder/'kernel-k27.macho')
         and proof['patch'] == sha(source['PATCH']) and proof['base_kernel'] == source['K']['ACTIVE'],
         'Preboot kernel pair')
    parse = source['G']['PARSER']
    image = parse(files[KC].read_bytes())
    pair['check_kernel'](image, folder/'kernel-k27.macho')
    runpy.run_path(str(HERE/'nfs-layout.py'))['verify'](parse(source['STOCK'].read_bytes()), image)
    base = set(parse((linked/'guest/kc.bin').read_bytes()).entries)
    imports = subprocess.check_output(['aarch64-linux-gnu-nm', '-u', files[MODULE]], text=True)
    check_gpu(set(image.entries), base, proof, imports)
    fit = read(work/'modules/fit-module.json')
    need(fit['schema'] == 'rec-fit-v1' and digests[MODULE] == fit['module'], 'FIT module')
    station = read(work/'station/station.json')
    need(station['schema'] == 'yudi-wifi-native-v1'
         and station['files'] == {n:digests['rec-wifi/'+n] for n in STATION}, 'station files')
    scratch = ROOT/'out'
    scratch.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as temp:
        abi, scripts = channel(Path(temp))
    need(all(station['files'][n] == v for n, v in scripts.items()), 'stale native scripts')
    for path, schema, field, binary in (
        ('panel/trackpad.json', 'rec-trackpad-v1', 'sha256', 'rec/yudi-native-display'),
        ('bridge/bridge.json', 'rec-trackpad-bridge-v1', 'bridge', 'bin/display-bridge')):
        info = read(work/path)
        need(info['schema'] == schema and info[field] == digests[binary], 'unpaired '+binary)
    receipt = dict(schema='rec-native-gpu-v1', bootable=False, graphics='YudiGpu',
                   wifi='native-v1', nfs=True, scan_abi=abi, components=digests,
                   kernel=proof['kernel'], pair=sha(folder/'pair.json'), guest=sha(linked/'guest/menu.json'))
    return (json.dumps(receipt, indent=2, sort_keys=True)+'\n').encode()
