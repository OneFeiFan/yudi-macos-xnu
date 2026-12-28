#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild the diagnostic module and project an opt-in sub-64 MiB tail."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import tempfile

HERE = Path(__file__).resolve().parent
TRACE = runpy.run_path(str(HERE/'trace-alloc.py'))
PAIR = runpy.run_path(str(HERE/'trace-kit.py'))
REC, HEADER = TRACE['REC'], TRACE['HEADER']
sha, require = REC['sha'], REC['require']
TAIL = HERE/'tail.h'


def project(directory):
    base = TRACE['project'](directory)
    header = directory/HEADER.name
    text = header.read_text()
    anchor = '/* The caller supplies'
    end = '#undef FKI_BIN\n'
    require(text.count(anchor) == text.count(end) == 1, 'allocation anchors changed')
    text = text.replace(anchor, TAIL.read_text()+'\n'+anchor)
    text = text.replace(end, end +
                        '\tif (!err && sizes[3].oom && r->owned < goal)\n'
                        '\t\tyudi_ram_tail(r, boot, goal, reserve);\n')
    header.write_text(text)
    return base, sha(header)


def build(modules, kernel, kit, dest):
    require(not dest.exists() and not dest.is_symlink(), 'use a new output')
    PAIR['check'](kit)
    with tempfile.TemporaryDirectory(dir=dest.parent) as td:
        root = Path(td)
        ref = root/'control'
        TRACE['build'](modules, kernel, kit, ref)
        require(sha(ref/'receipt.json') == PAIR['RECEIPT'], 'diagnostic control mismatch')
        control = json.loads((ref/'receipt.json').read_bytes())
        stage, = modules.glob('build.*/xnulinux/xnu-ko/scan-host.h')
        tree = stage.parents[2]
        new = root/'builds'/tree.name
        shutil.copytree(tree/'xnulinux', new/'xnulinux', ignore=shutil.ignore_patterns(
            '*.o', '*.cmd', '*.mod', '*.mod.c', '*.ko', 'Module.symvers', 'modules.order'))
        for component in ('host', 'scanout-provider/yudi-scanout'):
            rel = Path('graphics')/component/'Module.symvers'
            (new/rel).parent.mkdir(parents=True)
            shutil.copyfile(tree/rel, new/rel)
        base, header = project(new/'xnulinux/xnu-ko')
        require(base == control['projected_header'], 'wrong diagnostic source')
        tmp = root/'tail'
        tmp.mkdir()
        code, work, candidate = REC['projector'](tmp)
        result = code['module_build'](work, candidate, new.parent, kernel)
        require(sha(result.parent/HEADER.name) == header, 'header not applied')
        blob = result.read_bytes()
        require(b'YUDI_FKI_TAIL1 stop=' in blob and b'YUDI_FKI_END1 stop=' in blob,
                'missing diagnostic records')
        data = dict(schema=1, installed=False, baseline=control['baseline'], traced=sha(result),
                    source_header=sha(HEADER), patch=sha(TRACE['PATCH']), projected_header=header,
                    kernel_abi=sha(kernel/'Module.symvers'), builder=sha(HERE/'trace-alloc.py'),
                    control=PAIR['RECEIPT'], tail=sha(TAIL), tail_builder=sha(Path(__file__)))
        out = root/'output'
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
