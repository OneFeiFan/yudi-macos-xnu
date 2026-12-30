#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble the private, REC-only native runtime. No device access."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import os
import re
import runpy
import shutil
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
KIT = runpy.run_path(str(HERE.parent/'build/kit.py'))
BOOT = '74b37fdc08570824ec8cd3c518986e560dca38488af40434716d1958dd988432'
TC = runpy.run_path(str(ROOT/'tools/build-guest-trustcache.py'))
SHA = KIT['sha']
# The immutable REC firmware and the shared display ABI come from this pairing.
SHARED = {'WORK-DISK', 'MACOS-BUILD', 'REC-INPUT.sha256', 'bin/yudi-rec-mem',
          'modules/yudi_dma16.ko', 'modules/yudi_scanout.ko',
          'run-startup-worker.sh', 'pool-watch.sh', 'capture-startup-kernel.sh',
          'watch-iosurface-import.sh', 'share/freedreno_icd.json'}
PROGRAMS = ('start-main.sh', 'bridge-runtime.sh')
CONTROL = ('yudi-recovery.sh','yudi-stop.sh','yudi-frames.sh','menu.sh','activate.sh')
RETIRED = {'bin/xm2v-hostcall', 'bin/yudi-tu-server', 'lib/libxnu_m2v.so', 'host-runtime.sh',
           'guest/guest-install.sh'}
CHIP = '0x07030002'


def need(ok, why):
    if not ok:
        raise ValueError(why)


def paired(archive, folder, files):
    need(SHA(archive) == BOOT, 'unexpected shared REC inputs')
    with tarfile.open(archive, 'r:gz') as ar:
        def contents(name):
            item = ar.getmember('./'+name)
            need(item.isfile(), 'unexpected archive entry '+name)
            return ar.extractfile(item).read()
        rows = dict()
        for line in contents('sha256.installed').decode().splitlines():
            digest, name = line.split('  ')
            rows[name] = digest
        include = SHARED | {name for name in rows if name.startswith(('lib/', 'share/licenses/', 'rec-wifi/'))}
        for name in sorted(include - RETIRED - files.keys()):
            dest = folder/name
            need(dest.resolve().is_relative_to(folder) and name in rows, 'invalid input path')
            data = contents(name)
            need(sha256(data).hexdigest() == rows[name], 'bad shared input '+name)
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_bytes(data)
            dest.chmod(ar.getmember('./'+name).mode & 0o755)
        return rows, contents('boot-probe.sh').decode(), contents('firmware/trustcache.bin')


def bind(probe, old, new):
    for key in ('modules/xnu.ko','firmware/kc.bin','firmware/trustcache.bin'):
        need(probe.count(old[key]) == 1, 'missing boot binding '+key)
        probe = probe.replace(old[key], new[key])
    label = old['modules/xnu.ko'][:16]
    need(probe.count(label)==1 and probe.count('rec_wifi_native=1')==1, 'FIT label or radio')
    probe = probe.replace(label, new['modules/xnu.ko'][:16])
    probe = probe.replace('paired B13 boot probe', 'native boot probe')
    probe = probe.replace('original trustcache checksum', 'native trustcache checksum')
    return probe


def driver(kit, product, archive, base, work):
    receipt = json.loads((product/'TurnipMetal.json').read_bytes())
    lock = json.loads((HERE/'metal-lock.json').read_bytes())
    need(receipt == lock['build'] and SHA(archive) == lock['archive'], 'unpaired driver build')
    need(receipt['chips']==[CHIP] and receipt['gpu_abi']==2, 'unexpected GPU ABI')
    root = product/'TurnipMetal.bundle'
    files = {str(p.relative_to(root)): SHA(p) for p in root.rglob('*') if p.is_file()}
    need(files == receipt['files'] and not any(p.is_symlink() for p in root.rglob('*')), 'driver files changed')
    with tarfile.open(archive, 'r:gz') as tar:
        names = set()
        for m in tar:
            name = m.name.removeprefix('TurnipMetal.bundle/')
            need(m.isfile() and m.name == 'TurnipMetal.bundle/'+name and name not in names
                 and files[name] == sha256(tar.extractfile(m).read()).hexdigest(), 'driver archive contents')
            names.add(name)
        need(names == set(files), 'incomplete driver archive')
    (work/'base').write_bytes(base)
    trusted = kit/'firmware/trustcache.bin'
    tc = TC['build']([root], trusted, kit/'firmware/trustcache-manifest.json', work/'base')
    need(tc['added_entries']==2 and SHA(trusted)==lock['trustcache'], 'native driver trust cache')
    guest = kit/'guest'
    guest.mkdir()
    shutil.copyfile(product/'TurnipMetal.json', guest/'TurnipMetal.json')
    data = archive.read_bytes()
    (guest/'yudi-payload.img').write_bytes(data + bytes(-len(data)%4096))
    return SHA(trusted)


def build(inputs, work, product, archive, output):
    need(not output.exists() and not output.is_symlink(), 'use a new output')
    files = KIT['sources'](work)
    lock = json.loads(KIT['LOCK'].read_bytes())
    KIT['check_files'](files, lock['files'])
    raw = KIT['REC']['prepare'](work, files, lock)
    KIT['verify'](work/'native', raw)
    receipt = json.loads(raw)
    need(receipt['bootable'] is False, 'expected component receipt')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        tmp = Path(tmp)
        slot, kit = tmp/'runtime', tmp/'runtime/releases/staged'
        shutil.copytree(work/'native',kit)
        rows, probe, base = paired(inputs,kit,files)
        tc = driver(kit, product, archive, base, tmp)
        new = dict(lock['files'], **{'firmware/trustcache.bin':tc})
        (kit/'boot-probe.sh').write_text(bind(probe, rows, new))
        (kit/'GRAPHICS').write_text('native\n')
        (kit/'WIFI-ONCE').write_text(receipt['scan_abi']+'\n')
        need((kit/'MACOS-BUILD').read_text().strip()=='26B123','guest build mismatch')
        for name in PROGRAMS:
            shutil.copyfile(HERE/name,kit/name)
        for name in CONTROL:
            shutil.copyfile(HERE/name,kit/'rec'/name)
        for name in ('boot-probe.sh',*PROGRAMS,*('rec/'+name for name in CONTROL)):
            (kit/name).chmod(0o700)
        stock = kit/'REC-INPUT.sha256'
        original = stock.read_bytes()
        (kit/'rec/stock.sha256').write_bytes(original)
        pin = b'9e8e2654d2d64ea1b58f69047c262cbe2113f5787a3a49fea15bd38412fc8d04'
        need(original.count(pin+b'  /system/bin/yudi-recovery.sh\n')==1, 'REC controller pin')
        stock.write_bytes(original.replace(pin, SHA(kit/'rec/menu.sh').encode()))
        meta = dict(schema='rec-native-runtime-v1',graphics='native',payload=SHA(kit/'NATIVE-INPUT.json'),
                    driver=SHA(kit/'guest/TurnipMetal.json'),kc_sha256=new['firmware/kc.bin'],trustcache=tc,
                    rec=SHA(kit/'REC-INPUT.sha256'),source=SHA(HERE/'package.py'))
        (kit/'REC-INPUT.json').write_text(json.dumps(meta,sort_keys=True,indent=2)+'\n')
        for name,digest in lock['files'].items():
            need(SHA(kit/name)==digest,'changed '+name)
        names = sorted(str(p.relative_to(kit)) for p in kit.rglob('*') if p.is_file())
        need(not RETIRED.intersection(names), 'legacy service')
        manifest = kit/'sha256.installed'
        manifest.write_text(''.join(f'{SHA(kit/n)}  {n}\n' for n in names))
        start = kit/'start.sh'
        start.write_text((HERE/'start.sh.in').read_text().replace('@MANIFEST@',SHA(manifest)))
        start.chmod(0o700)
        for p in kit.rglob('*.sh'):
            subprocess.run(['sh','-n',p],check=True)
        subprocess.run(['sh','start.sh','--check'],cwd=kit,check=True)
        launcher = SHA(start)
        revision = 'kit-'+launcher[:16]
        (slot/'active.conf').write_text(f'revision={revision}\nlauncher_sha256={launcher}\n')
        (slot/'active.conf').chmod(0o600)
        kit.rename(kit.with_name(revision))
        slot.rename(output)
    return launcher


if __name__ == '__main__':
    os.umask(0o077)
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('rec_archive','components','metal_build','driver_archive','output'):
        cli.add_argument(name,type=Path)
    args=cli.parse_args()
    print('NATIVE_LAUNCHER',build(args.rec_archive,args.components,args.metal_build,args.driver_archive,args.output.absolute()))
