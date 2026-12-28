#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline only. Generate a separate header, not an installation kit."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tempfile

HERE = Path(__file__).resolve().parent
EXT = runpy.run_path(str(HERE.parent/'extents/project.py'))
CONTROL = '74782dd2396578cc64e55e5c35905c83f5fb87860c062658aa168dedb8b153b8'


def project(dest):
    dest = dest.resolve()
    if not dest.is_relative_to(EXT['OUT'].resolve()) or dest.exists():
        raise ValueError('need a new directory under repository out/')
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        tmp = Path(td)/'control'
        if EXT['project'](tmp)['candidate'] != CONTROL:
            raise ValueError('unexpected EXTENTS1 input')
        text = (tmp/'fki_extents.h').read_text()
    def replace(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError('allocation layout changed')
        text = text.replace(old, new)
    files = [HERE/name for name in ('choose.h', 'exact.h')]
    insert = '\n'.join(p.read_text() for p in files)
    replace('static inline void yudi_ram_release(',
            'static void yudi_release_chunk(struct fki_region *p);\n\nstatic inline void yudi_ram_release(')
    replace('fki_contig_free(&r->runs[--r->nr]);', 'yudi_release_chunk(&r->runs[--r->nr]);')
    replace('static void yudi_ram_tail(',insert+'\nstatic void yudi_ram_tail(')
    replace('unsigned int n = 0, skipped', 'int exact_probe = 0;\n\tunsigned int n = 0, skipped')
    replace('stop = "oom2";', 'stop = "oom2";\n\t\t\t\t\texact_probe = 1;')
    replace('stop = final_rc == -E2BIG', 'exact_probe = final_rc == -E2BIG;\n\t\t\tstop = final_rc == -E2BIG')
    replace('split[4], r->gaps);', 'split[4], r->gaps);\n\tif (exact_probe)\n'
            '\t\tyudi_try_exact(r, &trial, boot, goal, reserve);')
    meta = dict(installed=False, extents=CONTROL, projected=sha256(text.encode()).hexdigest(),
                sources={p.name: sha256(p.read_bytes()).hexdigest() for p in [Path(__file__), *files]})
    dest.mkdir()
    (dest/'fki_extents.h').write_text(text)
    (dest/'layout.json').write_text(json.dumps(meta, indent=2)+'\n')
    return meta


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('dest',type=Path)
    print(json.dumps(project(cli.parse_args().dest)))
