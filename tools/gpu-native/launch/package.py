#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble the private, REC-only native runtime. No device access."""
from hashlib import sha256
from pathlib import Path
import argparse
import json
import os
import runpy
import shutil
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
KIT = runpy.run_path(str(HERE.parent/'build/kit.py'))
PROBE = runpy.run_path(str(HERE/'probe.py'))
TC = runpy.run_path(str(ROOT/'tools/build-guest-trustcache.py'))
APPLE = runpy.run_path(str(HERE/'apple-stock.py'))
SHA = KIT['sha']
PROGRAMS = ('start-main.sh', 'bridge-runtime.sh')
CONTROL = ('yudi-recovery.sh','yudi-stop.sh','yudi-frames.sh','menu.sh','activate.sh')
RETIRED = {'bin/xm2v-hostcall', 'bin/yudi-tu-server', 'lib/libxnu_m2v.so', 'host-runtime.sh',
           'guest/guest-install.sh'}
CHIP = '0x07030002'


def need(ok, why):
    if not ok:
        raise ValueError(why)


def driver(kit, product, archive, apple_member, work):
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
    (work/'base').write_bytes(APPLE['read'](apple_member))
    (kit/'firmware').mkdir(exist_ok=True)
    trusted = kit/'firmware/trustcache.bin'
    tc = TC['build']([root], trusted, kit/'firmware/trustcache-manifest.json', work/'base')
    approved = {'Contents/MacOS/TurnipMetal', 'Contents/Resources/libAdrenoCompiler.dylib'}
    need(tc['base_sha256'] == APPLE['BASE_DIGEST'] and tc['base_entries'] == APPLE['BASE_COUNT']
         and tc['added_entries'] == 2 and tc['total_entries'] == APPLE['BASE_COUNT'] + 2
         and {item['path']: item['sha256'] for item in tc['binaries']} ==
         {name: lock['build']['files'][name] for name in approved}, 'unexpected driver trust set')
    need(SHA(trusted) == lock['trustcache'], 'native driver trust cache')
    guest = kit/'guest'
    guest.mkdir()
    shutil.copyfile(product/'TurnipMetal.json', guest/'TurnipMetal.json')
    data = archive.read_bytes()
    (guest/'yudi-payload.img').write_bytes(data + bytes(-len(data)%4096))
    return SHA(trusted)


def driver_only(product, archive, apple_member, output):
    """Build and check the driver payload in isolation, without a launcher or disk."""
    need(not os.path.lexists(output), 'choose a new driver output directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        kit = work/'driver'
        kit.mkdir()
        digest = driver(kit, product, archive, apple_member, work)
        need(not os.path.lexists(output), 'output already exists')
        kit.rename(output)
    return digest


def prepare(work):
    # Always verify the full development lock against this build's files.
    profile = PROBE['SHARED']['desktop']()
    pins = profile['files']
    files = {name: PROBE['SHARED']['regular'](work.absolute(), name) for name in pins}
    KIT['check_files'](files, pins)
    # The Wi-Fi staging tools only accept disposable outputs under the project.
    (ROOT/'out').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT/'out') as temp:
        abi, scripts = KIT['REC']['channel'](Path(temp))
    need(abi == profile['scan_abi'], 'unpaired station ABI')
    need(all(pins['rec-wifi/'+n] == v for n, v in scripts.items()), 'unpaired station scripts')
    receipt = dict(schema='yudi-native-desktop-v1', bootable=False, graphics='YudiGpu',
                   wifi='native-v1', nfs=True, scan_abi=abi, components=pins,
                   kernel=profile['kernel'])
    return files, (json.dumps(receipt, indent=2, sort_keys=True)+'\n').encode()


def launcher_script(name, install_mode=False):
    # Keep the host and memory preflights in the same mode as the real load.
    text = (HERE/name).read_text()
    if install_mode:
        call = 'boot-probe.sh" desktop'
        expected = {'start-main.sh': 1, 'start.sh.in': 2, 'bridge-runtime.sh': 0}
        need(text.count(call) == expected[name], 'unexpected boot-probe calls in ' + name)
        text = text.replace(call, 'boot-probe.sh" install')
    return text


def build(shared, work, product, archive, output, apple_member, image, disk, inode,
          install_mode=False):
    need(not os.path.lexists(output), 'use a new output')
    files, raw = prepare(work)
    receipt = json.loads(raw)
    need(receipt['bootable'] is False, 'expected component receipt')
    pins = receipt['components']
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        tmp = Path(tmp)
        slot, kit = tmp/'runtime', tmp/'runtime/releases/staged'
        kit.mkdir(parents=True)
        for name, source in files.items():
            dest = kit/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
            dest.chmod(0o600 if name.startswith(('modules/', 'firmware/')) else 0o700)
        (kit/'NATIVE-INPUT.json').write_bytes(raw)
        PROBE['copy_shared'](shared, kit, disk)
        tc = driver(kit, product, archive, apple_member, tmp)
        new = dict(pins, **{'firmware/trustcache.bin':tc})
        (kit/'boot-probe.sh').write_text(PROBE['render'](kit, new, image, disk, inode))
        (kit/'GRAPHICS').write_text('native\n')
        (kit/'WIFI-ONCE').write_text(receipt['scan_abi']+'\n')
        need((kit/'MACOS-BUILD').read_text().strip()=='26B123','guest build mismatch')
        for name in PROGRAMS:
            (kit/name).write_text(launcher_script(name, install_mode))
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
        for name,digest in pins.items():
            need(SHA(kit/name)==digest,'changed '+name)
        names = sorted(str(p.relative_to(kit)) for p in kit.rglob('*') if p.is_file())
        need(not RETIRED.intersection(names), 'legacy service')
        manifest = kit/'sha256.installed'
        manifest.write_text(''.join(f'{SHA(kit/n)}  {n}\n' for n in names))
        start = kit/'start.sh'
        start.write_text(launcher_script('start.sh.in', install_mode).replace('@MANIFEST@',SHA(manifest)))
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
    cli.add_argument('--apple-member', type=Path, required=True,
                     help='original 26B123 static cache member, verified offline')
    cli.add_argument('--driver-only', action='store_true',
                     help='only build the locked graphics payload, no REC inputs')
    cli.add_argument('--install-mode', action='store_true',
                     help='make a separate single-user slot for first installation')
    cli.add_argument('--disk-image', type=Path)
    cli.add_argument('--work-disk')
    cli.add_argument('--inode', type=int)
    cli.add_argument('shared', type=Path, nargs='?')
    cli.add_argument('components', type=Path, nargs='?')
    for name in ('metal_build', 'driver_archive', 'output'):
        cli.add_argument(name, type=Path)
    args = cli.parse_args()
    if args.driver_only:
        if any((args.shared, args.components, args.install_mode, args.disk_image, args.work_disk, args.inode)):
            cli.error('--driver-only takes only metal_build, driver_archive and output')
        print('NATIVE_DRIVER', driver_only(args.metal_build, args.driver_archive,
                                           args.apple_member, args.output.absolute()))
    else:
        if not all((args.shared, args.components, args.disk_image, args.work_disk, args.inode)):
            cli.error('runtime requires shared files, components, --disk-image, --work-disk and --inode')
        print('NATIVE_LAUNCHER', build(args.shared, args.components, args.metal_build,
                                       args.driver_archive, args.output.absolute(), args.apple_member,
                                       args.disk_image, args.work_disk, args.inode, args.install_mode))
