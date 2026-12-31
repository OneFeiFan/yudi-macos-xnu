#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Prepare the pinned OrangeFox 16 recovery sources, including the device overlay."""
import argparse
import hashlib
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile

HERE = Path(__file__).resolve().parent
PATCH = 'patches/0008-standalone-recovery.patch'
SHA = '55a4dfacb33e9ebf75f67d9ac536fa8dc668ee10324a95b978e4d1e8389ff5e8'


REQUIRED = {"msm_kgsl.ko", "msm_drm.ko", "qcom_dma_heaps.ko"}


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def modules(folder):
    # Check only supplied label/order evidence. No vendor binaries in the output.
    load = folder / "modules.load.recovery"
    seq = [Path(name).name for name in load.read_text().split()]
    graph = {}
    for line in (folder / "modules.dep").read_text().splitlines():
        name, _, deps = line.partition(":")
        graph[Path(name).name] = {Path(dep).name for dep in deps.split()}
    need = set(REQUIRED)
    for name in REQUIRED:
        if name not in graph:
            raise ValueError(f"Missing dependency information for {name}")
        need.update(graph[name])
    missing = sorted(n for n in need if n not in seq or not (folder / n).is_file())
    if missing:
        raise ValueError("Incomplete recovery module set: " + ", ".join(missing))
    print("Recovery module list", sha(load), "entries", len(seq), "required", len(need))


def check(path, expected):
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f'unexpected source or product: {path}')


def prepare(base, device, dst):
    cfg = device / 'macos'
    check(cfg / PATCH, SHA)
    check(cfg / 'fox16.refs', hashlib.sha256((HERE / 'fox16.refs').read_bytes()).hexdigest())
    pins = dict(row.split('=') for row in (cfg / 'REVISIONS').read_text().splitlines())
    files = dict(row.split('  ')[::-1] for row in (cfg / 'ramdisk.sha256').read_text().splitlines())
    projects = {'recovery': 'bootable/recovery', 'device': 'device/xiaomi/yudi', 'vold': 'system/vold'}
    dst.mkdir()
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(dst))
    if pins != {'recovery': '0f7831d3240f4c3925a0b5fd7d2c907ddf8704c2',
                'device': 'ea948e195f842f20c39ee0cc8a1327058ae668b7',
                'vold': '953de9608eb78380b3c4e39e801c2bc0af7dbddc'}:
        raise ValueError('unexpected recovery, board or vold revision')
    for name, path in projects.items():
        root = dst / path
        root.mkdir(parents=True)
        with sp.Popen(['git', '-C', base / path, 'archive', pins[name]], stdout=sp.PIPE) as ar:
            sp.run(['tar', '-xf', '-', '--no-same-owner', '--same-permissions'], stdin=ar.stdout, cwd=root, check=True)
        if ar.returncode:
            raise ValueError('incomplete Git archive: ' + name)
    board = dst / projects['device']
    fox = dst / projects['recovery']
    sp.run(['sha256sum', '--quiet', '-c', cfg / 'modules.sha256'], cwd=board, check=True)
    for n in ('0002', '0004', '0005', '0007', '0006', '0008'):
        if n == '0008':
            patch = cfg / PATCH
        else:
            patch, = (board / 'patches').glob(n + '-*.patch')
        sp.run(['git', 'apply', '--no-index', '--whitespace=nowarn', patch],
               cwd=dst / projects['vold'] if n == '0006' else fox, env=env, check=True)
    overlay = board / 'recovery/root'
    scripts = {'system/bin/yudi-' + n + '.sh' for n in ('recovery', 'select', 'storage', 'launch', 'stop', 'frames')}
    assets = scripts | {'twres/languages/zh_CN.xml'}
    if len(files) != 18 or not assets <= files.keys():
        raise ValueError('unexpected OrangeFox manifest')
    for name in sorted(files):
        src = cfg / 'ramdisk' / name
        if name in assets:
            check(src, files[name])
            if name.endswith('.sh'):
                sp.run(['sh', '-n', src], check=True)
            sp.run(['install', '-Dm755' if name.endswith('.sh') else '-Dm644', src, overlay / name], check=True)
        elif name in ('twres/languages/en.xml', 'twres/pages/reboot.xml'):
            theme = 'common' if 'languages' in name else 'portrait_hdpi'
            check(fox / 'gui/theme' / theme / name[6:], files[name])
    with tempfile.TemporaryDirectory(dir=dst) as tmp:
        # The standalone ramdisk pins its own display helper. Desktop input
        # changes must only enter through the selected release on /data.
        root = Path(tmp)
        revision = '0938318c91701f90937d6904e3a2c8bd108d7ebd'
        paths = ['tools/boot-native', 'vendor/anland/common', 'tools/boot-menu/input-day',
                 'tools/boot-menu/input-resume', 'tools/boot-menu/keyboard-day']
        with sp.Popen(['git', '-C', HERE.parents[1], 'archive', revision, '--',
                       *paths], stdout=sp.PIPE) as ar:
            sp.run(['tar', '-xf', '-', '--no-same-owner'], stdin=ar.stdout, cwd=root, check=True)
        if ar.returncode:
            raise ValueError('incomplete display helper sources')
        build = root / 'tools/boot-menu/input-resume/rebind.py'
        runpy.run_path(str(build))["build"](root / "out/bin")
        panel = root / "out/bin/yudi-native-display"
        name = 'system/bin/yudi-native-display'
        check(panel, files[name])
        sp.run(['install', '-Dm755', panel, overlay / name], check=True)
    print('Recovery sources prepared', pins, flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('base', 'device', 'output'):
        p.add_argument('--' + arg, type=Path, required=True)
    a = p.parse_args()
    prepare(a.base.resolve(), a.device.resolve(), a.output.absolute())
