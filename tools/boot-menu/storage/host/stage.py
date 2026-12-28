#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project and optionally cross-build the isolated REC backing-space candidate."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1]
ROOT = MENU.parents[1]
POWER = MENU / 'power-wake'
WATCH = 'Yudi-Watch.command'
BASE = {
    'host.h': 'b9968cbb90ef075c4e5f6d3aa0e5184462598809ee6f10a7a5b2d84ed7da8017',
    'wire.h': 'f1d16356770db393481a68631eebe53369274792fdd40d0ceb36aed917011c29',
    'guest.h': '607e6d6c02264e368e722a914c016deceed3cad99a75b57ad1a3734f2ddfbf8b',
    WATCH: 'bef31730d421be7c926cf37739f1e9edb6195f04219d0d9da177b6aa1d92d3cf',
}
BUILDER = 'b6c9cabeaa9548763fd1e6ba57ad1deb64e89c37b875dd39a2a1f88d5249c88a'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def project(tree):
    tree.mkdir(mode=0o700)
    runpy.run_path(str(HERE.parent / 'day/stage.py'))['build'](tree / WATCH)
    for name in BASE:
        if name != WATCH:
            shutil.copyfile(POWER / name, tree / name)
        if digest(tree / name) != BASE[name]:
            raise ValueError('unexpected base ' + name)
    inputs = [HERE / name for name in ('stage.py', 'wire.patch', 'watch.patch')]
    for patch in inputs[1:]:
        with patch.open('rb') as src:
            subprocess.run(['patch', '-s', '--batch', '--forward', '-p1', '-F0'],
                           cwd=tree, stdin=src, check=True)
    subprocess.run(['/bin/sh', '-n', tree / WATCH], check=True)
    (tree / WATCH).chmod(0o755)
    inputs += [HERE.parent / 'day' / name for name in ('stage.py', 'office.patch')]
    inputs += [HERE.parent / 'office-agent.sh', POWER / 'stage.py']
    return dict(schema='storage-host-candidate-v1', deployed=False, base=BASE,
                inputs={str(p.relative_to(ROOT)): digest(p) for p in inputs},
                projected={n: digest(tree / n) for n in BASE})


def compile_pair(work, kit, tree, net, anland, vulkan):
    # Keep the release builder and its ABI checks intact. Rebind only the
    # temporary runpy instance to projected headers, never a release lock.
    if digest(POWER / 'stage.py') != BUILDER:
        raise ValueError('review power-wake builder before projecting')
    api = runpy.run_path(str(POWER / 'stage.py'))
    (work / 'build-input-bridge.py').symlink_to(MENU / 'build-input-bridge.py')
    headers = work / 'candidate'
    api['guest'].__globals__['HERE'] = headers
    for name in ('input', 'bridge'):
        (work / name).mkdir()
    obj, driver = api['guest'](work / 'input', tree, net)
    host = api['host'](work / 'bridge', kit, anland, vulkan)
    binary = work / 'bridge/power/display-bridge'
    if b'YudiWorkSpace\0' not in obj.read_bytes() or b'/sys/module/xnu/parameters/disk\0' not in binary.read_bytes():
        raise ValueError('missing storage endpoints')
    for name in ('host.h', 'wire.h'):
        key = str((headers / name).relative_to(ROOT))
        if host['inputs'].pop(key) != digest(headers / name):
            raise ValueError('staged bridge input changed')
    obj.rename(headers / 'XnuInput.o')
    binary.rename(headers / 'display-bridge')
    return dict(bridge=host, guest=driver)


def build(out, build_args=()):
    if ROOT / 'out' not in out.parents or out.exists() or out.is_symlink():
        raise ValueError('use a fresh output directory in out/')
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as temp:
        work = Path(temp)
        folder = work / 'candidate'
        receipt = project(folder)
        if build_args:
            receipt.update(compile_pair(work, *build_args))
        (folder / 'candidate.json').write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')
        folder.rename(out)
        for name in (WATCH, 'XnuInput.o', 'display-bridge'):
            if (out / name).exists():
                print(name, digest(out / name))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--cross', nargs=5, type=Path, metavar=('KIT', 'DVM', 'NET', 'ANLAND', 'VULKAN'))
    args = parser.parse_args()
    if args.output.is_symlink():
        raise ValueError('output must not be a symlink')
    build(args.output.resolve(), [p.resolve() for p in (args.cross or ())])
