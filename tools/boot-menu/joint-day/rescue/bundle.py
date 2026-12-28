#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build offline service files for e7f4e3b6 and a separate next-REC selector projection."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1]
ROOT = MENU.parents[1]
SAFE = runpy.run_path(str(MENU/'restore-safety/stage.py'))
RAM = runpy.run_path(str(MENU/'ram-profile/profile.py'))
REC = '2150dc81f94d494bb4d0fd95113f69c0eb6aa9bc8e9c9a6fc7108a877343c078'
BOOT = '691f9d1764982f967a3b10fdd22fb6bee003abcd0029d0c3cdd7d996227b74a2'
SELECT = 'fc751b2e6d694a247401f2e15ead24c8203bf6d368f628139669dc316457ed6f'
REJECT = (SAFE['FAILED'],
    'ca5ff38eec72bd141098fad871e4d7a058aaab27af6eb9192dc5e3d7599e5587',
    'ecafab151ef281b94cb984d3274a6fdd55d68ed01f2db20f5eb00387aa99065c',
    '51197fc408d73af2b37c697a8659d15b0ad241a31d8b1f1dd82cc551aa57c331')
ASSISTANT = '5bae5974115ff0695cf0a16cf5fa63c2147cb55036e363017bd96641ab4185a5'
edit = SAFE['edit']


def digest(data):
    return hashlib.sha256(data).hexdigest()


def home_header():
    # Reproduce the file-picker additions from files/pick-ui.py even when
    # the private OrangeFox tree is absent. Reject any source drift before
    # applying session guards. A stock header cannot drive the file menu.
    source = (MENU/'yudi-once.hpp').read_text()
    anchor = '    if (pid < 0) return false;'
    picker = '#include "pick.hpp"\n' + edit(source, anchor, anchor+"""
    if (!pair && !strcmp(op,"run") && yudi_pick::current().committed) {
        auto &p=yudi_pick::current();
        p.result=p.serve(pid);
        p.clear();
    }""")
    if digest(picker.encode()) != SAFE['PICKER']:
        raise ValueError('unexpected picker source')
    return runpy.run_path(str(MENU/'session/relink.py'))['header'](picker)


def project():
    # Keep restore-past-failed bound to its original reviewed pair. Only the
    # predicates in normal review, selection and publication change.
    selector = SAFE['selector']((ROOT/'tools/installer/select-kit.sh').read_text())
    if digest(selector.encode()) != SELECT:
        raise ValueError('wrong base selector')
    header = home_header()
    header = edit(header, 'return sha == "'+REJECT[0]+'";',
                  'return '+' ||\n           '.join('sha == "'+k+'"' for k in REJECT)+';')
    tests = 'known_failed() {\n    case "$1" in\n'+''.join(
        '        '+k+') return 0 ;;\n' for k in REJECT)+'    esac\n    return 1\n}\n'
    selector = edit(selector,'permit_target() {',tests+'permit_target() {')
    selector = edit(selector,'if [ "$1" = "$failed" ]; then','if known_failed "$1"; then')
    selector = edit(selector,'elif [ "$old" != "$failed" ]; then','elif ! known_failed "$old"; then')
    selector = edit(selector,'if [ "$sha" != "$failed" ]; then','if ! known_failed "$sha"; then')
    return {'next-rec/yudi-once.hpp':header.encode(),'next-rec/select-kit.sh':selector.encode()}


def build(session, out):
    if ROOT/'out' not in out.parents or out.resolve()!=out or os.path.lexists(out):
        raise ValueError('use a fresh path below out/')
    def pinned(path, expected):
        f = session/path
        if f.resolve()!=f or not f.is_file() or digest(f.read_bytes())!=expected:
            raise ValueError('unexpected '+path)
        return f
    launcher = RAM['LAUNCHER']
    pinned('image/recovery.img',REC)
    archive = pinned('prepared/kit-'+launcher[:16]+'.tar.gz',RAM['KIT'])
    if RAM['verify'](archive)!=launcher:
        raise ValueError('boot policy mismatch')
    selector=pinned('prepared/select-kit.sh',SELECT)
    data=('revision=kit-'+launcher[:16]+'\nlauncher_sha256='+launcher+'\n').encode()
    pinned('prepared/candidate.conf',digest(data))
    transfer=runpy.run_path(str(MENU/'files/continuity/stage.py'))
    first=pinned('installer/rec-files/Yudi-Exchange.zip',transfer['INPUT'])
    assistant=transfer['project'](first.read_bytes())
    if digest(assistant)!=ASSISTANT:
        raise ValueError('unmatched receipt helper')
    history=(HERE/'protect.sh').read_bytes()
    for name,sha in [('new',launcher),('old',SAFE['CURRENT']),('bad',REJECT[-1])]:
        if history.count((name+'='+sha+'\n').encode())!=1:
            raise ValueError('unknown maintenance profile')
    files={'checks/ram.sh':RAM['generate']().encode(), 'checks/history.sh':history,
           'finder/Yudi-Exchange.zip':assistant, **project()}
    # Never use the proposed next selector in place of the sealed selector
    # on the currently installed REC.
    record=dict(schema='yudi-day-service-v1',boot=BOOT,recovery=REC,launcher=launcher,
                selector=digest(selector.read_bytes()),archive=RAM['KIT'],deployed=False,
                rejected=list(REJECT),files={k:digest(v) for k,v in files.items()})
    files['service.json']=(json.dumps(record,sort_keys=True,indent=2)+'\n').encode()
    out.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    with TemporaryDirectory(dir=out.parent) as tmp:
        scratch=Path(tmp)/'package'
        for name,data in files.items():
            dest=scratch/name
            dest.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
            dest.write_bytes(data)
            if name.endswith('.sh'):
                subprocess.run(['sh','-n',dest],check=True)
        (scratch/'SHA256SUMS').write_text(''.join(
            f'{digest(files[k])}  {k}\n' for k in sorted(files)))
        subprocess.run(['sha256sum','--quiet','--strict','-c','SHA256SUMS'],cwd=scratch,check=True)
        if os.path.lexists(out):
            raise ValueError('output already exists')
        scratch.rename(out)
    return record


if __name__=='__main__':
    os.umask(0o077)
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('session',type=Path)
    cli.add_argument('output',type=Path)
    args=cli.parse_args()
    print(json.dumps(build(args.session.absolute(),args.output.absolute()),sort_keys=True))
