#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Reproduce the REC small-span controller, then change only the FKI owner table."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import struct
import subprocess as sp
import tempfile

HERE = Path(__file__).resolve().parent
PROJ = runpy.run_path(str(HERE/'project.py'))
TAIL, OUT = PROJ['TAIL'], PROJ['OUT']
PAIR, HEADER, REC = TAIL['PAIR'], TAIL['HEADER'], TAIL['REC']
sha, require = REC['sha'], REC['require']


def abi(module, tmp):
    def dump(section):
        path = tmp/section
        sp.run(['aarch64-linux-gnu-objcopy', '--dump-section', f'{section}={path}',
                module, tmp/'copy.ko'], check=True)
        return path.read_bytes()
    data = dump('__versions')
    require(len(data) == 104*64, 'wrong number of ABI records')
    versions = sorted(struct.iter_unpack('<Q56s', data))
    require(len({n for _, n in versions}) == len(versions), 'duplicate version')
    imports = sorted(sp.check_output(['aarch64-linux-gnu-nm', '-u', module]).splitlines())
    info = sorted(x for x in dump('.modinfo').split(b'\0')
                  if x.startswith((b'vermagic=', b'depends=', b'parmtype=', b'name=')))
    require(imports and any(b'vermagic=5.10.272 ' in i for i in info), 'unexpected kernel')
    return versions, imports, info


def build(modules, kernel, kit, dest):
    require(dest.is_relative_to(OUT.resolve()) and not dest.exists() and not dest.is_symlink(),
            'use a fresh directory under out/')
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        root = Path(td)
        control = root/'prior'
        TAIL['build'](modules, kernel, kit, control)
        require(sha(control/'receipt.json') == PAIR['TAIL_RECEIPT'], 'fallback control drift')
        prior = json.loads((control/'receipt.json').read_bytes())
        projected = root/'header'
        meta = PROJ['project'](projected)
        require(meta['tail_projected'] == prior['projected_header'], 'unpaired header')
        stage, = modules.glob('build.*/xnulinux/xnu-ko/scan-host.h')
        tree = stage.parents[2]
        new = root/'builds'/tree.name
        shutil.copytree(tree/'xnulinux', new/'xnulinux', ignore=shutil.ignore_patterns(
            '*.o', '*.cmd', '*.mod', '*.mod.c', '*.ko', 'Module.symvers', 'modules.order'))
        header = new/'xnulinux/xnu-ko'/HEADER.name
        require(sha(header) == sha(HEADER), 'unpaired module source')
        shutil.copyfile(projected/HEADER.name, header)
        for component in ('host', 'scanout-provider/yudi-scanout'):
            rel = Path('graphics')/component/'Module.symvers'
            (new/rel).parent.mkdir(parents=True)
            shutil.copyfile(tree/rel, new/rel)
        temp = root/'ext'
        temp.mkdir()
        code, work, candidate = REC['projector'](temp)
        module = code['module_build'](work, candidate, new.parent, kernel)
        require(sha(module.parent/HEADER.name) == meta['candidate'], 'unapplied projection')
        blob = module.read_bytes()
        require(b'YUDI_FKI_END1 stop=' in blob and b'YUDI_FKI_EXTENTS1 stop=' in blob
                and b'YUDI_FKI_TAIL1 stop=' not in blob, 'wrong output')
        require(abi(module, root) == abi(control/'xnu-diagnostic.ko', root),
                'changed imports, version CRCs or module parameters')
        out = root/'out'
        out.mkdir()
        data = dict(prior, traced=sha(module), projected_header=meta['candidate'],
                    extents=meta, extent_builder=sha(Path(__file__)), parent=PAIR['TAIL_RECEIPT'])
        shutil.copyfile(module, out/'xnu-diagnostic.ko')
        (out/'receipt.json').write_text(json.dumps(data, sort_keys=True, indent=2)+'\n')
        REC['RADIO']['publish'](out, dest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('modules', 'kernel', 'installer', 'dest'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    build(*(p.resolve() for p in vars(args).values()))
