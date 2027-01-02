#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a direct panel consumer with the current REC input readers."""
from pathlib import Path
import argparse
import json
import os
import runpy
import subprocess as sp
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PAD = runpy.run_path(str(HERE.parent/'trackpad/stage.py'))
digest, require = PAD['digest'], PAD['require']
BRIDGE = ROOT/'source/graphics/display-bridge'
XNU = ROOT/'source/xnulinux'
DECODER = 'c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d:libdisplay_producer/anland_tablet.h'


def stage(tree, repo):
    record = PAD['stage'](tree)
    native = tree/PAD['N']
    sp.run(['patch', '--batch', '--forward', '--fuzz=0', '-s', '-p1', '-i', HERE/'local-input.patch'],
           cwd=native, check=True)
    # Share the resume-aware built-in reader with the established recovery
    # stack. Do not compile the socket producer or the display token loop.
    source = (native/'native.c').read_text()
    reader = source[source.index('struct input {'):source.index('static int listen_private(')]
    require('local_input(fd,&ev);' in reader and 'static int open_input(' in reader, 'evdev projection changed')
    (native/'evdev-source.h').write_text(reader)
    decoder = native/'anland_tablet.h'
    decoder.write_bytes(sp.check_output(['git','-C',repo,'show',DECODER]))
    require(digest(decoder)=='78f90046f878afc202cf31e5fe34490f4613f8fd922d9f64751bee439cb11bbf',
            'unexpected tablet decoder')
    extra = [*HERE.glob('*.h'), HERE/'build.py', HERE/'panel.c', HERE/'local-input.patch',
             XNU/'shared_scanout.h', XNU/'kexts/XnuInput/YudiPenWire.h',
             ROOT/PAD['N']/'panel-kms.h', ROOT/PAD['N']/'kms.h',
             *(BRIDGE/n for n in ('bridge-keyboard.h','bridge-pen.h','anland_device.h','display_viewport.h'))]
    record['panel_inputs'] = {str(p.relative_to(ROOT)):digest(p) for p in extra}
    record['pen_decoder'] = digest(decoder)
    # Volume up raises the volume here. The older recovery stack keeps its
    # three taps of it for the accessibility shortcuts.
    record['flags'] = dict(PAD['FLAGS'],YUDI_REC_ACCESSIBILITY='0')
    flags = ['-D'+key+'='+val for key,val in record['flags'].items()]
    for inc in (native, ROOT/PAD['N'], tree/'vendor/anland/common', XNU, BRIDGE):
        flags.extend(['-I',str(inc)])
    return record, flags


def build(repo,out):
    require(not os.path.lexists(out) and ROOT/'out' in out.resolve().parents, 'choose new output under out/')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        tree=Path(tmp).resolve()
        record, flags=stage(tree,repo)
        result=tree/'product'
        result.mkdir()
        binary=result/'yudi-native-display'
        sp.run(['aarch64-linux-gnu-gcc',*flags,'-std=gnu11','-Wall','-Wextra','-Werror','-O2',
                '-fstack-protector-strong','-static','-Wl,-z,noexecstack','-I/usr/include/libdrm',
                HERE/'panel.c','-lm','-o',binary],check=True)
        sp.run(['aarch64-linux-gnu-strip',binary],check=True)
        data=binary.read_bytes()
        require(b'YUDI_PANEL_STARTED' in data and b'YUDI_TRACKPAD_READY' in data and
                not any(x in data for x in (b'anland-selected',b'YUDI_NATIVE_BRIDGE',b'libvulkan.so')),
                'unexpected panel consumer')
        record.update(schema='rec-panel-v1',sha256=digest(binary),installed=False)
        (result/'panel.json').write_text(json.dumps(record,indent=2,sort_keys=True)+'\n')
        result.rename(out)
        print(record['sha256'],out/binary.name)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('decoder_repo',type=Path)
    cli.add_argument('output',type=Path)
    args=cli.parse_args()
    build(args.decoder_repo,args.output)
