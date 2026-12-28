#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Export opt-in REC radio binaries at build time. Never package a work tree."""
from pathlib import Path
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
WIFI = HERE/'wifi'
HOST = ('scan-abi.h', 'scan-host.h', 'scan-slot.h')
STATION = ('scan-abi.h', 'scan.h', 'scan.c', 'scan-run.inc')
NET = ('ld-linux-aarch64.so.1', 'libc.so.6', 'libm.so.6', 'libslirp.so.0',
       'libglib-2.0.so.0', 'libpcre2-8.so.0')
SCRIPTS = ('guest.sh', 'auto.sh', 'lease.sh', 'link.sh', 'radio.sh')
RUN = (*NET, *SCRIPTS, 'wpa_supplicant', 'wpa_cli', 'xnu-net', 'busybox',
       'libnl-3.so.200', 'libnl-genl-3.so.200', 'libcrypto.so.3')
LICENSES = ('busybox-static', 'libc6.txt', 'libglib2.0-0t64.txt', 'libnl-3-200',
            'libnl-genl-3-200', 'libpcre2-8-0.txt', 'libslirp0.txt', 'libssl3t64', 'wpa')


def require(ok, why):
    if not ok:
        raise ValueError('REC radio: '+why)


def digest(f):
    require(f.is_file() and f.stat().st_size and f.resolve() == f.absolute(), 'missing or linked '+f.name)
    return hashlib.sha256(f.read_bytes()).hexdigest()


def exact(folder, expected):
    require(folder.is_dir() and folder.resolve() == folder.absolute(), 'invalid directory')
    actual = set()
    for f in folder.rglob('*'):
        require(not f.is_symlink(), 'linked input')
        if not f.is_dir():
            require(f.is_file(), 'non-file input')
            actual.add(f.relative_to(folder).as_posix())
    require(actual == set(expected), 'unexpected file set')


def recipe():
    names = set(HOST+STATION+SCRIPTS+('scan-host.patch', 'scan-station.patch',
               'ubuntu-arm64.sha256', 'wpa.config', 'build.sh'))
    return {n: digest(WIFI/n) for n in names} | {
        'xnu_net.c': digest(HERE.parent/'installer/network/xnu_net.c'),
        'build-kmods.sh': digest(HERE.parent/'build-kmods.sh')}


def base(modules):
    rev = (modules/'SOURCE-REVISION').read_text().strip()
    require(re.fullmatch('[0-9a-f]{40}', rev), 'invalid module revision')
    return dict(modules=rev, fki=digest(modules/'KERNEL-REVISION'),
                original=digest(modules/'xnu.ko'), exports=digest(modules/'Module.symvers'))


def host_proof(folder, modules):
    return dict(schema=1, base=base(modules), inputs=recipe(), module=digest(folder/'xnu.ko'))


def save(folder, name, data):
    (folder/name).write_text(json.dumps(data, sort_keys=True, indent=2)+'\n')


def export_host(build, modules, dest):
    found = list(build.glob('build.*/xnulinux/xnu-ko/scan-abi.h'))
    require(len(found) == 1, 'need a single host build')
    actual = found[0].parent
    for name in HOST:
        require(digest(actual/name) == digest(WIFI/name), 'host mismatch '+name)
    require(digest(build/'xnu.ko') == digest(actual/'xnu.ko'), 'changed host module')
    # Reconstruct the exact writer that kbuild should have compiled.
    src = ROOT/'source/xnulinux'
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        tmp = Path(d)
        shutil.copyfile(src/'xnu-ko/xnu_main.c', tmp/'xnu_main.c')
        for p in (src/'fki-memory/xnu-ko.patch', src/'fki-memory/host-service.patch', WIFI/'scan-host.patch'):
            subprocess.run(['patch','-s','--batch','--forward','--fuzz=0','-p1','-i',p], cwd=tmp, check=True)
        require(digest(tmp/'xnu_main.c') == digest(actual/'xnu_main.c'), 'unexpected writer source')
        out = tmp/'host'
        out.mkdir()
        shutil.copyfile(actual/'xnu.ko',out/'xnu.ko')
        require(digest(out/'xnu.ko') == digest(build/'xnu.ko'), 'host copy mismatch')
        save(out,'host.json',host_proof(out,modules))
        publish(out, dest)


def publish(stage, dest):
    require(not dest.exists() and not dest.is_symlink(), 'use a new destination')
    stage.rename(dest)


def inventory():
    return {'modules/xnu.ko','modules/host.json','station/RUN.sha256'} | {
            'station/run/'+n for n in RUN} | {'station/licenses/'+n for n in LICENSES}


def check_host(folder, modules):
    exact(folder, ('xnu.ko', 'host.json'))
    require(json.loads((folder/'host.json').read_text()) == host_proof(folder,modules),
            'module, revision or build inputs changed')


def receipt(folder, kit):
    check_host(folder/'modules', kit/'modules')
    rev = (kit/'SOURCE-REVISION').read_text().strip()
    require(rev == base(kit/'modules')['modules'], 'kit revision mismatch')
    run = folder/'station/run'
    for name in NET+SCRIPTS:
        expected = (kit/'network' if name in NET else WIFI)/name
        require(digest(run/name) == digest(expected), 'station mismatch '+name)
    sums = ''.join(f'{digest(run/n)}  {n}\n' for n in sorted(RUN))
    require((folder/'station/RUN.sha256').read_bytes() == sums.encode(), 'station checksum mismatch')
    return dict(schema=1, revision=rev, files={n:digest(folder/n) for n in inventory()})


def verify(folder, kit):
    exact(folder, inventory() | {'radio.json'})
    require(json.loads((folder/'radio.json').read_text()) == receipt(folder,kit),
            'mixed radio artifacts')


def export_radio(host, station, kit, dest):
    check_host(host, kit/'modules')
    actual = station/'wpa/wpa_supplicant'
    for name in STATION:
        require(digest(actual/'yudi'/name) == digest(WIFI/name), 'station source '+name)
    require(digest(actual/'.config') == digest(WIFI/'wpa.config'), 'WPA config')
    exact(station/'run', RUN)
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        out = Path(d)/'radio'
        for rel in sorted(inventory()):
            part, name = rel.split('/',1)
            src = (host if part == 'modules' else station)/name
            dst = out/rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            expected = digest(src)
            shutil.copyfile(src,dst)
            require(digest(dst) == expected, 'changed during export '+name)
        save(out, 'radio.json', receipt(out,kit))
        verify(out,kit)
        publish(out,dest)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    subs=parser.add_subparsers(dest='cmd', required=True)
    for action, names in [('host','build modules dest'),('pair','host station kit dest')]:
        cmd = subs.add_parser(action)
        for name in names.split():
            cmd.add_argument(name,type=Path)
    args = vars(parser.parse_args())
    action = args.pop('cmd')
    try:
        (export_host if action == 'host' else export_radio)(**args)
        print('REC radio', action, 'verified')
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
