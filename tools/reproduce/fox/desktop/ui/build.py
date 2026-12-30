#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the optional retry UI over a pinned, read-only desktop companion."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import tempfile

HERE=Path(__file__).resolve().parent
BASE=HERE.parent
SHARED=HERE.parents[3]/"boot-menu/wifi/desktop"
ROOT=BASE.parents[3]
BASE_SHA={
    'Choice.m':'b1d49c6048e3f2024fdf8c79567b64700433311656f9fe591aaa5002849d72c4',
    'build.py':'bb812056e19e69506058a738bd2cbe38b4bfb30d7468175af3476645c5d0802f',
    'decision.h':'fd63eeabd5d850461e1fddc65cfe72f293596a331a4626bfb054491b84516469',
    'candidate.h':'63171c21d2dc22625166776f3f2bfcc5031128d751a07947384971eaf0d18715',
}


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def project(tmp):
    """Reuse ticket I/O, cache parsing, network labels, activation and entry point."""
    if ROOT/'out' not in tmp.resolve().parents or any(tmp.iterdir()):
        raise ValueError('need an empty work directory under out/')
    for name,digest in BASE_SHA.items():
        raw=((SHARED if name.endswith(".h") else BASE)/name).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=digest:
            raise ValueError('review changed desktop source '+name)
        (tmp/name).write_bytes(raw)
    for name in ('session.h','review.inc'):
        (tmp/name).write_bytes(((SHARED/"ui" if name.endswith(".h") else HERE)/name).read_bytes())
    path=tmp/'Choice.m'
    source=path.read_text()

    def section(start,end):
        return source[source.index(start):source.index(end)]

    # Preserve the original app and diagnostic build. Only the isolated
    # foreground application's presentation and retry flow change.
    body=section('// SPDX','// Neither Return')
    body+=section('static BOOL allowed(', 'static void permission(')
    body+=section('static NSArray<NSData *> *candidates(', 'static BOOL confirm(')
    body+=section('static void stop(', 'static void run(')
    body+='#include "review.inc"\n\n'+source[source.index('int main(void)'):]
    path.write_text(body)


def build(sdk,out):
    if ROOT/'out' not in out.parents or out.exists() or out.is_symlink():
        raise ValueError('choose a fresh app output path in out/')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        projection=Path(tmp)
        project(projection)
        runner=runpy.run_path(str(projection/'build.py'))['build']
        runner.__globals__['ROOT']=ROOT
        runner(sdk,out)
        ui=dict(base=BASE_SHA,
                source={name:sha((SHARED/"ui" if name.endswith(".h") else HERE)/name) for name in ('session.h','review.inc','build.py')},
                projected=sha(projection/'Choice.m'),build=sha(out/'build.json'))
        (out/'ui.json').write_text(json.dumps(ui,sort_keys=True,indent=2)+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('sdk',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    build(args.sdk.resolve(),args.out.resolve())
