#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Isolate the low-stop experiment from the real EXTENTS1 build and installation."""
from pathlib import Path
import argparse
import json
import runpy
import tempfile
from hashlib import sha256

HERE = Path(__file__).resolve().parent
EXT = runpy.run_path(str(HERE.parent/'extents/project.py'))
BASE = '74782dd2396578cc64e55e5c35905c83f5fb87860c062658aa168dedb8b153b8'


def project(dest):
    dest = dest.resolve()
    if not dest.is_relative_to(EXT['OUT'].resolve()) or dest.exists():
        raise ValueError('need a fresh directory inside out/')
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        old = Path(tmp)/'old'
        if EXT['project'](old)['candidate'] != BASE:
            raise ValueError('EXTENTS1 drift')
        code = (old/'fki_extents.h').read_text()
    def insert(old, new):
        nonlocal code
        if code.count(old) != 1:
            raise ValueError('ambiguous anchor')
        code = code.replace(old, new)
    src = HERE/'retain.h'
    insert('static void yudi_ram_tail(', src.read_text()+'\nstatic void yudi_ram_tail(')
    insert('unsigned int n = 0, skipped', 'int anchor = 0;\n\tunsigned int n = 0, skipped')
    insert('stop = "low";','stop = "low";\n\t\t\t\t\tanchor = 1;')
    cleanup = ('\tfor (unsigned int i = n; i; --i)\n\t\tfki_contig_free(&pending[i - 1]);\n'
               '\tfor (unsigned int i = skipped; i; --i)\n\t\tfki_contig_free(&low[i - 1]);')
    insert(cleanup, '\tif (!anchor) {\n'+'\n'.join('\t'+l for l in cleanup.splitlines())+'\n\t}')
    insert('split[4], r->gaps);', 'split[4], r->gaps);\n\tif (anchor)\n'
           '\t\tyudi_anchor_low(r, &trial, pending, n, low, boot, goal, reserve);')
    data = dict(extents=BASE, candidate=sha256(code.encode()).hexdigest(), installed=False,
                generator=sha256(Path(__file__).read_bytes()).hexdigest(),
                retain=sha256(src.read_bytes()).hexdigest())
    dest.mkdir()
    (dest/'fki_extents.h').write_text(code)
    (dest/'anchor.json').write_text(json.dumps(data,indent=2)+'\n')
    return data


if __name__=='__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    print(json.dumps(project(p.parse_args().output)))
