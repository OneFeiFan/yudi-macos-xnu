#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Opt the verified yudi direct desktop into E/P scheduling. No flash operations."""
import argparse
import json
import os
import runpy
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PANEL = runpy.run_path(str(HERE.parent / 'panel/assemble.py'))
digest, change, need, write = (PANEL[n] for n in ('digest', 'change', 'need', 'write'))
BASE = '1579ce06ba0c66a74ef9ae715ac5bbe869718c4ea07dcad32ddfd19f903d9b39'


def build(base, modules, out):
    need(not os.path.lexists(out), 'choose new output')
    need(digest(base/'start.sh') == BASE and
         not any(f.is_symlink() for f in base.rglob('*')), 'unexpected source desktop')
    subprocess.run(['sh', 'start.sh', '--check'], cwd=base, check=True)
    hashes = {n: h for h, n in (row.split('  ') for row in (base/'sha256.installed').read_text().splitlines())}
    files = {str(p.relative_to(base)) for p in base.rglob('*') if p.is_file()}
    need(files == set(hashes) | {'start.sh', 'sha256.installed'}, 'unexpected source files')
    for name in ('yudi_dma16.ko', 'yudi_scanout.ko', 'yudi_gpu.ko'):
        need(digest(modules/name) == hashes['modules/'+name], 'provider mismatch: '+name)
    check = runpy.run_path(str(PANEL['EXCLUSIVE']/'verify.py'))
    check['module'](modules/'xnu.ko')
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as wd:
        slot = Path(wd)/'slot'
        kit = slot/'releases/new'
        shutil.copytree(base, kit)
        name = 'modules/xnu.ko'
        before = hashes[name]
        shutil.copyfile(modules/'xnu.ko', kit/name)
        after = digest(kit/name)
        probe = (kit/'boot-probe.sh').read_text()
        need(probe.count(before) == 2 and before != after, 'unexpected module anchors')
        probe = change(probe.replace(before, after), before[:16], after[:16])
        native = json.loads((kit/'NATIVE-INPUT.json').read_bytes())
        need(native['components'][name] == before, 'native metadata mismatch')
        native['components'][name] = after
        write(kit/'NATIVE-INPUT.json', native)
        rec = json.loads((kit/'REC-INPUT.json').read_bytes())
        rec['payload'] = digest(kit/'NATIVE-INPUT.json')
        probe = PANEL['amp_probe'](probe, (kit/name).read_bytes(), rec, required=True)
        (kit/'boot-probe.sh').write_text(probe)
        write(kit/'REC-INPUT.json', rec)
        for path in [name, 'boot-probe.sh', 'NATIVE-INPUT.json', 'REC-INPUT.json']:
            hashes[path] = digest(kit/path)
        manifest = kit/'sha256.installed'
        original = digest(manifest)
        manifest.write_text(''.join(f'{hashes[n]}  {n}\n' for n in sorted(hashes)))
        start = kit/'start.sh'
        start.write_text(change(start.read_text(), original, digest(manifest)))
        subprocess.run(['sh','-n','boot-probe.sh'], cwd=kit, check=True)
        subprocess.run(['sh','start.sh','--check'], cwd=kit, check=True)
        sha = digest(start)
        rev = 'kit-'+sha[:16]
        kit.rename(kit.with_name(rev))
        (slot/'active.conf').write_text(f'revision={rev}\nlauncher_sha256={sha}\n')
        slot.rename(out)
        print(rev, after)


if __name__ == '__main__':
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ['base','modules','output']:
        cli.add_argument(key, type=Path)
    args = cli.parse_args()
    build(args.base, args.modules, args.output)
