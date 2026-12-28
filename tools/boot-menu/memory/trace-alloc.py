#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a separate allocation witness. Never overwrite or label it as a release."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REC = runpy.run_path(str(HERE.parent / 'rec-wlan.py'))
sha, require = REC['sha'], REC['require']
HEADER = REC['ROOT'] / 'source/xnulinux/xnu-ko/fki_extents.h'
PATCH = HERE / 'trace-alloc.patch'


def project(directory):
    header = directory / HEADER.name
    require(sha(header) == sha(HEADER), 'different allocation source')
    subprocess.run(['patch', '--batch', '--forward', '-s', '--fuzz=0',
                    '-p1', '-i', PATCH], cwd=directory, check=True)
    return sha(header)


def build(modules, kernel, installer, dest):
    require(not dest.exists() and not dest.is_symlink(), 'destination must be new')
    expected = installer / 'rec-wlan/xnu.ko'
    radio = installer / 'rec-radio/modules'
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        root = Path(d)
        # Rebuild the actual route-v2 writer, not the intermediate radio driver.
        REC['build_module'](modules, kernel, installer/'modules', radio, root/'control')
        require(sha(root/'control/xnu.ko') == sha(expected), 'control differs from installed kit')
        stage, = modules.glob('build.*/xnulinux/xnu-ko/scan-host.h')
        tree = stage.parents[2]
        new = root/'builds'/tree.name
        shutil.copytree(tree/'xnulinux', new/'xnulinux', ignore=shutil.ignore_patterns(
            '*.o', '*.cmd', '*.mod', '*.mod.c', '*.ko', 'Module.symvers', 'modules.order'))
        for component in ('host', 'scanout-provider/yudi-scanout'):
            rel = Path('graphics')/component/'Module.symvers'
            (new/rel).parent.mkdir(parents=True)
            shutil.copyfile(tree/rel, new/rel)
        header = project(new/'xnulinux/xnu-ko')
        tmp = root/'trace'
        tmp.mkdir()
        code, work, candidate = REC['projector'](tmp)
        result = code['module_build'](work, candidate, new.parent, kernel)
        require(sha(result.parent/HEADER.name) == header, 'header not applied')
        require(b'YUDI_FKI_END1 stop=' in result.read_bytes() and
                b'YUDI_FKI_END1 stop=' not in expected.read_bytes(), 'missing diagnostic delta')
        data = dict(schema=1, installed=False, baseline=sha(expected), traced=sha(result),
                    source_header=sha(HEADER), patch=sha(PATCH), projected_header=header,
                    kernel_abi=sha(kernel/'Module.symvers'), builder=sha(Path(__file__)))
        out = root/'diagnostic'
        out.mkdir()
        shutil.copyfile(result, out/'xnu-diagnostic.ko')
        (out/'receipt.json').write_text(json.dumps(data, sort_keys=True, indent=2)+'\n')
        REC['RADIO']['publish'](out, dest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('modules', 'kernel', 'installer', 'dest'):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    build(*(f.resolve() for f in vars(args).values()))
