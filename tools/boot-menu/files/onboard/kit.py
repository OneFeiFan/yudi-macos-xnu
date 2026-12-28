#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bind the optional first fetch to FILE-9. Only export needs a source tree."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import tempfile

HERE = Path(__file__).resolve().parent
FORMAT = 'finder-once-v1'
PREFIX = 'system/bin/yudi-files/'
CONTROL = 'yudi-file-first'
GUEST = 'Yudi-Exchange.zip'
RAM = (PREFIX+CONTROL, PREFIX+GUEST)
BASE = 'yudi-file-picked'
LIBS = ('ld-linux-aarch64.so.1', 'libc.so.6', 'libcrypto.so.3')
PUBLIC = ('first/build.sh', 'first/read-only.h', 'first/stage.py', 'flow.h', 'owner.h',
          'Exchange.command', 'choose.pl', 'README.md', 'LICENSE', 'rec-files.py', 'rec-files.h')
TOOLS = ('onboard/stage.py', 'onboard/kit.py')
BUILT = ('sources/authorize.c', 'sources/exchange.c', 'sources/archive.h', 'sources/'+GUEST)
INPUTS = (*PUBLIC, *TOOLS, *BUILT, 'RUN.sha256', 'base/authorize.c', 'base/exchange.c')


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def file(path):
    need(stat.S_ISREG(path.lstat().st_mode), 'expected regular file '+path.name)
    return path.read_bytes()


def sha(path):
    return hashlib.sha256(file(path)).hexdigest()


def directory(path):
    need(stat.S_ISDIR(path.lstat().st_mode), 'expected directory '+path.name)
    return path


def base(kit):
    path = directory(directory(kit)/'rec-files')
    pair = json.loads(file(path/'files.json'))
    need(pair['schema']=='single-selection-v1' and
         set(pair['ram'])=={PREFIX+n for n in (*LIBS,BASE)} and
         pair['ram'][PREFIX+BASE]==sha(path/BASE) and
         0<len(file(path/GUEST))<=1048576 and pair['finder']==sha(path/GUEST) and
         pair['station']=={n:sha(path/n) for n in ('xnu-net','guest.sh')},
         'first fetch requires its original file station and archive')
    runpy.run_path(str(HERE.parents[1]/'rec-files.py'))['has_client'](pair['finder'])
    return pair


def record(kit, path, inputs):
    pair = base(kit)
    need(isinstance(inputs,dict) and set(inputs)==set(INPUTS) and
         all(re.fullmatch('[0-9a-f]{64}',v) for v in inputs.values()) and
         all(inputs[n]==pair['inputs'][n] for n in ('flow.h','owner.h','rec-files.h')) and
         inputs['sources/'+GUEST]==pair['finder'], 'mismatched sources or archive')
    elf = file(path/CONTROL)
    need(elf.startswith(b'\x7fELF\x02\x01') and elf[18:20]==b'\xb7\0' and
         all(x in elf for x in (b'GET /get HTTP/1.1', b'first\0', GUEST.encode(), pair['finder'].encode())),
         'expected the paired AArch64 first fetch controller')
    return dict(schema=FORMAT, exchange=sha(kit/'rec-files/files.json'), inputs=inputs,
                ram={RAM[0]:hashlib.sha256(elf).hexdigest(), RAM[1]:pair['finder']})


def verify(kit):
    path = directory(kit/'rec-onboard')
    need({p.name for p in path.iterdir()}=={CONTROL,'onboard.json'}, 'unexpected first fetch kit')
    data = json.loads(file(path/'onboard.json'))
    need(data==record(kit,path,data['inputs']), 'mismatched first fetch receipt')
    return data


def export(build, kit):
    build = build.absolute()
    pair = base(kit)
    files = HERE.parent
    src = {n:files/n for n in PUBLIC}
    src.update({'LICENSE':files.parents[2]/'LICENSE', 'rec-files.py':files.parent/'rec-files.py',
                'rec-files.h':files.parents[1]/'installer/network/rec-files.h'})
    src.update({n:build/n for n in BUILT})
    receipt = {}
    for line in file(build/'inputs.sha256').decode().splitlines():
        digest,name = line.split('  ',1)
        path = Path(os.path.normpath(name))
        need(path.is_absolute() and path not in receipt, 'ambiguous first build inputs')
        receipt[path] = digest

    def match(path):
        need(path in receipt and receipt[path]==sha(path), 'stale first build: '+path.name)
        return receipt.pop(path)

    inputs = {n:match(f) for n,f in src.items()}
    inputs.update({n:sha(files/n) for n in TOOLS})
    for name in LIBS:
        need(match(build/'user'/name)==pair['ram'][PREFIX+name], 'mismatched recovery library')
    need(match(build/'user'/GUEST)==pair['finder'], 'wrong first fetch archive')
    helper = build/'user'/BASE
    expected = match(helper)
    # No absolute build paths in the redistributable kit. The three remaining
    # receipts identify FILE-9's generated inputs and the station manifest.
    need(len(receipt)==3 and {p.name for p in receipt}=={'authorize.c','exchange.c','RUN.sha256'},
         'missing original station or FILE-9 receipt')
    for p,digest in receipt.items():
        inputs['RUN.sha256' if p.name=='RUN.sha256' else 'base/'+p.name] = digest
    need(inputs['base/authorize.c']=='77776ce2636cf3e66dadf340c4af14d9ce1a9d4c654d395e76939202a700b6d2' and
         inputs['base/exchange.c']=='91dddbdf2d975ff5b634fd3ea66ed123e0d6788c5206963b44e4a185fa8dc638' and
         inputs['RUN.sha256']==sha(kit/'rec-radio/station/RUN.sha256'), 'unpaired FILE-9 build')
    with tempfile.TemporaryDirectory(dir=kit) as scratch:
        stage = Path(scratch)/'rec-onboard'
        stage.mkdir()
        shutil.copyfile(helper,stage/CONTROL)
        need(sha(stage/CONTROL)==expected, 'controller changed during export')
        data = record(kit,stage,inputs)
        (stage/'onboard.json').write_text(json.dumps(data,sort_keys=True,indent=2)+'\n')
        target = kit/'rec-onboard'
        need(not os.path.lexists(target), 'output already exists')
        stage.rename(target)
    return verify(kit)


def install(kit, root):
    data = verify(kit)
    dst = directory(root)
    for name in Path(PREFIX).parts:
        dst = directory(dst/name)
    for path,digest in base(kit)['ram'].items():
        need(sha(root/path)==digest, 'install the paired FILE-9 runtime first')
    with tempfile.TemporaryDirectory(dir=dst) as scratch:
        staged = Path(scratch)
        published = []
        try:
            for folder,name,mode in (('rec-onboard',CONTROL,0o755),('rec-files',GUEST,0o644)):
                shutil.copyfile(kit/folder/name,staged/name)
                (staged/name).chmod(mode)
                need(sha(staged/name)==data['ram'][PREFIX+name], 'staging changed')
            for name in (CONTROL,GUEST):
                os.link(staged/name,dst/name)
                published.append(name)
        except BaseException:
            for name in published:
                if os.path.samestat((dst/name).lstat(),(staged/name).lstat()):
                    (dst/name).unlink()
            raise
    return data


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('kit',type=Path)
    op = cli.add_mutually_exclusive_group(required=True)
    op.add_argument('--verify',action='store_true')
    op.add_argument('--build',type=Path)
    op.add_argument('--ramdisk',type=Path)
    args = cli.parse_args()
    if args.build:
        export(args.build,args.kit)
    elif args.ramdisk:
        install(args.kit,args.ramdisk)
    else:
        verify(args.kit)
    print('finder-once-v1 OK')
