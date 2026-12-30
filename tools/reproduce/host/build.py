#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild independent REC user-space tools. Never link a guest or operate a device."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import os
import shutil
import subprocess as sp

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MENU = ROOT/'tools/boot-menu'
GPU = ROOT/'tools/gpu-native'
SYSROOT = 'fd0d80b7015a1f84d3b7c2855324684d24fd154db911402141fbddbf06d54cb2'
MEMORY = 'efcde944c6551d36753915ce6bb6f93ef162e82cdba3826da35102ecae975707'
ANLAND = 'c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d'
FILES = {
    'bin/display-bridge': 'bridge/display-bridge',
    'bin/yudi-gpu': 'service/yudi-gpu',
    'bin/yudi-gpu-probe': 'service/yudi-gpu-probe',
    'bin/yudi-rec-mem': 'memory/yudi-rec-mem',
    'rec/yudi-native-display': 'panel/yudi-native-display',
    'rec/yudi-host': 'helpers/yudi-host',
    'rec/yudi.sh': 'helpers/yudi.sh',
    'rec/yudi-bt': 'bluetooth/yudi-bt',
    'rec/yudi-bt.sh': MENU/'bluetooth/yudi-bt.sh',
    'gpu.sh': GPU/'build/gpu.sh',
}


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def run(*args, cwd=ROOT, **kw):
    sp.run(args, cwd=cwd, check=True, **kw)


def build_bridge(inputs, work):
    # Only distribution headers, five third-party DSOs and Anland sources.
    # Neither a previously linked display bridge nor a runtime tarball is read.
    spec = HERE/'sysroot.sha256'
    if digest(spec) != SYSROOT:
        raise ValueError('wrong bridge sysroot')
    wanted = {row.split('  ', 1)[1] for row in spec.read_text().splitlines()}
    actual = set()
    for subtree in ('lib', 'include'):
        folder = inputs/subtree
        if folder.is_symlink():
            raise ValueError('invalid sysroot directory')
        for item in folder.rglob('*'):
            if item.is_symlink():
                raise ValueError('unexpected symlink: '+str(item))
            if item.is_file():
                actual.add(item.relative_to(inputs).as_posix())
    if actual != wanted:
        raise ValueError('unexpected bridge header or library set')
    run('sha256sum', '--quiet', '-c', spec, cwd=inputs)
    sdk = work/'sdk'
    sdk.mkdir()
    shutil.copytree(inputs/'lib', sdk/'lib')
    project = work/'anland'
    project.mkdir()
    archive = work/'producer.tar'
    run('git', '-C', inputs/'anland', 'archive', '--output', archive, ANLAND,
        'libdisplay_producer', 'common')
    run('tar', '-xf', archive, '-C', project)
    inc = inputs/'include'
    lib = sdk/'lib'
    # Build the actual public producer API used for linking. This is a
    # build-time dependency, not a replacement for the tablet's distro libs.
    src = project/'libdisplay_producer'
    sources = ['display_producer', 'anland_audio', 'anland_camera', 'anland_device',
               'anland_buffer_registry', '../common/socket_utils', 'anland_present',
               'anland_scene', 'anland_scene_legacy', 'anland_pacing', 'anland_de_backend',
               'anland_window_map']
    run('aarch64-linux-gnu-gcc', '-std=gnu11', '-shared', '-fPIC', '-pthread',
        '-I', src, '-I', project/'common', '-I', inc/'pipewire-0.3', '-I', inc/'spa-0.2',
        *(src/(n+'.c') for n in sources), '-L', lib, '-l:libpipewire-0.3.so.0',
        '-Wl,-soname,libdisplay_producer.so', '-o', lib/'libdisplay_producer.so')
    (sdk/'bridge-sdk.sha256').write_text(''.join(
        f'{digest(p)}  lib/{p.name}\n' for p in sorted(lib.iterdir())))
    run('python3', '-IB', MENU/'trackpad/bridge.py', sdk, inputs/'anland', inc, work/'bridge')


def build_bluetooth(work):
    # Reproduce the installed profile from tracked source. The diagnostic
    # CLI and its tests stay in the developer tree.
    src = work/'bt-src'
    src.mkdir()
    for p in (MENU/'bluetooth').iterdir():
        if p.suffix == '.go' or p.name == 'go.mod':
            shutil.copyfile(p, src/p.name)
    run('patch', '--batch', '--forward', '--fuzz=0', '-p4', '-i', HERE/'installed-bt.patch', cwd=src)
    if digest(src/'main.go') != 'c90ff077c65ab459c346390d0076bae43354870630bda9fbcfc030e24c1c0cdd':
        raise ValueError('unexpected Bluetooth source projection')
    dest = work/'bluetooth'
    dest.mkdir()
    run('go', 'build', '-trimpath', '-buildvcs=false', '-o', dest/'yudi-bt', '.', cwd=src,
        env=dict(os.environ, GOOS='linux', GOARCH='arm64', CGO_ENABLED='0'))


def build(inputs, output):
    if ROOT/'out' not in output.parents or os.path.lexists(output):
        raise ValueError('use a fresh destination under out/')
    output.parent.mkdir(parents=True, exist_ok=True)
    os.environ.update(GOTOOLCHAIN='local', GOPROXY='off', GOSUMDB='off',
                      GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='file', LC_ALL='C')
    if sp.check_output(['go', 'env', 'GOVERSION'], text=True).strip() != 'go1.25.0':
        raise ValueError('need Go 1.25.0')
    lock = json.loads((ROOT/'manifests/native-components.json').read_bytes())['files']
    lock['bin/yudi-rec-mem'] = MEMORY
    with TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        os.environ.update(GOCACHE=str(work/'go-cache'))
        build_bridge(inputs, work)
        run('bash', MENU/'memory/build.sh', work/'memory')
        run('bash', GPU/'build/service.sh', work/'service')
        run('python3', '-IB', MENU/'trackpad/stage.py', work/'panel')
        build_bluetooth(work)
        run('python3', '-IB', MENU/'rec-tools/pack.py', work/'helpers')
        stage = work/'result'
        stage.mkdir()
        hashes = {}
        for name, rel in FILES.items():
            path = work/rel
            if path.is_symlink() or digest(path) != lock[name]:
                raise ValueError('different host file '+name)
            dest = stage/name
            dest.parent.mkdir(exist_ok=True)
            shutil.copyfile(path, dest)
            dest.chmod(0o700)
            hashes[name] = digest(dest)
        receipt = dict(files=hashes, anland=ANLAND, sysroot=SYSROOT,
                       bridge=json.loads((work/'bridge/bridge.json').read_bytes()))
        (stage/'receipt.json').write_text(json.dumps(receipt, indent=2, sort_keys=True)+'\n')
        stage.rename(output)
    print('HOST_TOOLS_EXACT', len(hashes))


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    build(args.inputs.resolve(strict=True), args.output.absolute().parent.resolve()/args.output.name)
