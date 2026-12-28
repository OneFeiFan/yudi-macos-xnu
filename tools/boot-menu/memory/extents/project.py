#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate only the isolated FKI extent candidate. No module or kit changes."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
OUT = HERE.parents[3]/'out'
TAIL = runpy.run_path(str(HERE.parent/'tail-build.py'))
PATCH = HERE/'handles.patch'


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def project(dest):
    dest = dest.resolve()
    if not dest.is_relative_to(OUT.resolve()) or dest.exists():
        raise ValueError('use a new directory below repository out/')
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        work = Path(tmp)
        header = work/'fki_extents.h'
        shutil.copyfile(TAIL['HEADER'], header)
        _, original = TAIL['project'](work)
        if original != '8fb2519643dfb580940d3b73ee3d402507519f55759380391e65a7a8d895c5c5':
            raise ValueError('tail projection changed')
        subprocess.run(['patch', '-s', '--batch', '--forward', '--fuzz=0', '-p1', '-i', PATCH],
                       cwd=work, check=True)
        meta = dict(installed=False, tail_projected=original, candidate=digest(header),
                    patch=digest(PATCH), generator=digest(Path(__file__)))
        dest.mkdir()
        shutil.copyfile(header, dest/header.name)
        (dest/'inputs.json').write_text(json.dumps(meta, indent=2)+'\n')
        return meta


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output', type=Path)
    print(json.dumps(project(cli.parse_args().output)))
