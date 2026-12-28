#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the optional single-panel foreground client without changing the paired installer."""
from pathlib import Path
import argparse
import json
import runpy
import tempfile

HERE=Path(__file__).resolve().parent
UI=HERE.parent/'ui'
BASE=runpy.run_path(str(UI/'build.py'))
sha=BASE['sha']
ROOT=BASE['ROOT']


def project(dest):
    BASE['project'](dest)
    path=dest/'review.inc'
    if sha(path)!='f8596788c744716727554dae64e3c40aae30121695133bc2871196c321e0092d':
        raise ValueError('review changed confirmation interface')
    src=path.read_text()
    # Keep the platform checks, target comparison, post and cancellation logic.
    src=src[:src.index('static NSString *timeText')] + src[src.index('static struct yd_reply bytesOf'):]
    src=src[:src.index('static enum ui_state review(')] + (HERE/'quick.inc').read_text() + src[src.index('    CWInterface *current=nil;'):]
    src=src.replace('        unsigned count=findStation();','''        // Consume the exact ticket that woke the panel, never its replacement.
        unsigned count=station ? 1 : findStation();''')
    src=src.replace('        // No observation of future tickets', '''        if (status==UI_READY) {
            if (preparePanel(location)) continue;
            closeRequest(NO);
            return;
        }
        // No observation of future tickets''')
    src=src.replace('// The preparation panel owns no ticket, radio handle, selection or timer.\n// Only an explicit foreground retry or the initial open takes a snapshot.','')
    path.write_text(src)
    (dest/'window.h').write_bytes((HERE/'window.h').read_bytes())


def build(sdk,out):
    if ROOT/'out' not in out.parents or out.exists() or out.is_symlink():
        raise ValueError('choose fresh output under out/')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        p=Path(tmp)
        project(p)
        runner=runpy.run_path(str(p/'build.py'))['build']
        runner.__globals__['ROOT']=ROOT
        runner(sdk,out)
        receipt={str(f.relative_to(ROOT)):sha(f) for f in
                 [HERE/k for k in ('quick.inc','window.h','build.py')]+
                 [UI/k for k in ('session.h','review.inc','build.py')]}
        receipt['projection']=sha(p/'review.inc')
        receipt['app']=sha(out/'build.json')
        (out/'quick.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n')


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('sdk',type=Path)
    cli.add_argument('out',type=Path)
    a=cli.parse_args()
    build(a.sdk.resolve(),a.out.resolve())
