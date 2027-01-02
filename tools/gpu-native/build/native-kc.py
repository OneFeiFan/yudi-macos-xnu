#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble and audit a native REC fileset from the current k27 build."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
XN = ROOT/'source/xnulinux'
WIFI = ROOT/'tools/boot-menu/wifi/native'
CHECK = runpy.run_path(str(XN/'scripts/verify-hosted-kc.py'))
DRIVERS = CHECK['NATIVE']
MEASURED = 'e91d713706f9955a8d82f50aa3dba8e89a1d0d220b40ac90e415c3f7a3a58bbc'
TOOLS = {
    'kc-build.py': '419492d712b09a8361b0fd166894bf93e8900525b84d99d81d1ecbefa05759f3',
    'fileset_kc.py': '1ad73dc20e332aaa9712c57f16bb80e525e92513e94e34d77633a271e89d4236',
    'kc_reloc.py': '2480d2cde815ee2f56466aab26e91a0c76b48fea14c839e48baad8084684a3cc',
    'kc_native.py': '8ded0c2109568510e38095fd76521a93294eb6f7e800ffe89a082767ac7b76fd',
}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def driver_specs(inputs, work):
    """Derive the ten 26B123 bundle definitions from source and this build's objects."""
    specs = []
    for name, manifest in zip(DRIVERS, inputs, strict=True):
        base = ROOT/'tools/gpu-native/guest' if name == 'YudiGpu' else XN/'kexts'/name
        spec = json.loads((base/(name+'.json')).read_bytes())
        if spec['bundle'] != 'org.xnulinux.driver.'+name:
            raise ValueError('unexpected bundle for '+name)
        expected = [name+'.o']
        if name == 'YudiGpu':
            stage = runpy.run_path(str(base/'stage.py'))
            expected = sorted(Path(n).stem+'.o' for n in (*stage['CORE'], *stage['OURS'])
                              if n.endswith('.cpp'))
        elif name == 'XnuDisplay':
            spec['libraries']['org.xnulinux.driver.YudiGpu'] = '1.0.0'
        elif name == 'XnuBluetooth':
            expected = ['XnuBluetooth.o', 'QbtTty.o']
        elif name == 'XnuUsb':
            expected = ['XnuUsb.o', 'channel.o']
        elif name == 'XnuEthernet':
            expected = ['controller-probe.o', 'scan-guest.o', 'scan-client.o',
                        'station-probe.o', 'XnuEthernet.o']
            # 26B123 controller and station ABI. The native driver keeps en0.
            wlan = 'com.apple.iokit.IO80211Family'
            spec['libraries'].update({wlan: '1.0.0', 'com.apple.iokit.IOSkywalkFamily': '1.0.0'})
            spec['personalities']['YudiWifiAbi'] = dict(
                CFBundleIdentifier=spec['bundle'], IOClass='YudiWifiAbi', IOProviderClass='IOResources',
                IOResourceMatch='YudiXnu0Gate', IOMatchCategory='YudiWifiAbi')
            ethernet = spec['vtable']
            if ethernet.pop('ignore_slots', None) != [16]:
                raise ValueError('unexpected Ethernet ABI')
            spec['vtable'] = [
                ethernet,
                {'base_kext': wlan, 'base': 'IO80211Controller', 'slots': 471, 'class': 'YudiWifiAbi'},
                {'base_kext': wlan, 'base': 'IO80211InfraProtocol', 'slots': 684, 'class': 'YudiStationProbe'},
            ]
        objects = [Path(n) for n in json.loads(manifest.read_bytes())]
        if ([p.name for p in objects] != expected
                or not all(p.is_absolute() and p.is_file() and not p.is_symlink() for p in objects)):
            raise ValueError('wrong or missing driver objects for '+name)
        spec['objects'] = str(manifest.resolve(strict=True))
        path = work/(name+'.json')
        path.write_text(json.dumps(spec, indent=2)+'\n')
        specs.append(path)
    return specs


def build(dvm, kernel, inputs, out):
    if os.path.lexists(out):
        raise ValueError('choose a new output')
    nfs = runpy.run_path(str(WIFI/'nfs-layout.py'))
    pair = runpy.run_path(str(WIFI/'pair.py'))
    stock = dvm/'out/kc/kc27.bin'
    if digest(stock) != nfs['STOCK']:
        raise ValueError('need the 26B123 vendor fileset')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as scratch:
        work = Path(scratch)
        specs = driver_specs(inputs, work)
        scripts = work/'scripts'
        scripts.mkdir()
        for name, pin in TOOLS.items():
            shutil.copyfile(dvm/'scripts'/name, scripts/name)
            if digest(scripts/name) != pin:
                raise ValueError('unexpected k27 tool '+name)
        for patch in ('kc-compact-prelink.patch', 'kc-preserve-checks.patch'):
            subprocess.run(['git', 'apply', '--whitespace=error', XN/'scripts'/patch],
                           env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(work.parent)),
                           cwd=work, check=True)
        linker = scripts/'kc-build.py'
        if digest(linker) != MEASURED:
            raise ValueError('unexpected measured linker')
        (work/'k27').mkdir()
        shutil.copyfile(dvm/'k27/segaddrs.json', work/'k27/segaddrs.json')
        keep = (dvm/'configs/kc-keep.txt').read_text().splitlines()
        for line in (XN/'xnu-patches/kc-keep-extra.txt').read_text().splitlines():
            if line and not line.startswith('#') and line not in keep:
                keep.append(line)
        di, = [s[9:] for s in (dvm/'k27/try.sh').read_text().splitlines() if s.startswith('DI_KEXTS=')]
        images, = shlex.split(di)
        if not images.startswith('com.apple.driver.DiskImages'):
            raise ValueError('unexpected disk images list')
        keep += images.split()+list(pair['NFS'])
        result = work/'output'
        result.mkdir()
        target = result/'kc.bin'
        with (result/'link.log').open('w') as log:
            subprocess.run([sys.executable, '-IB', WIFI/'nfs-layout.py', '--native-k27',
                            stock, kernel, target, '--keep', *keep, '--native', *specs],
                           stdout=log, cwd=work, check=True)
        report = CHECK['verify'](work, target, split=True, loans=True, native=True)
        from fileset_kc import Kernelcache
        image = Kernelcache(target.read_bytes())
        nfs['verify'](Kernelcache(stock.read_bytes()), image)
        pair['check_kernel'](image, kernel)
        report.update(kernel_sha256=digest(kernel), nfs=True, fki_loans=True,
                      stock_sha256=nfs['STOCK'], verified_boot=False)
        (result/'verify.json').write_text(json.dumps(report, indent=2)+'\n')
        result.rename(out)
        print('NATIVE_KC', report['kc_sha256'])


if __name__ == '__main__':
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('dvm', 'kernel', 'out'):
        cli.add_argument(name, type=Path)
    cli.add_argument('objects', type=Path, nargs=len(DRIVERS), metavar='OBJECTS',
                     help='objects.json for each driver in order: '+', '.join(DRIVERS))
    args = cli.parse_args()
    build(args.dvm.resolve(), args.kernel.resolve(), args.objects, args.out.absolute())
