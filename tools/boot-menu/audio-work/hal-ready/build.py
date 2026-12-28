#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link and inspect a desktop XnuAudio experiment without installing it."""
from argparse import ArgumentParser
from gzip import GzipFile
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import runpy
import subprocess as sp
import tarfile
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
E=runpy.run_path(str(HERE/'evidence.py'))
ROOT,HAL,XCODE,BUILD,BINARY,PLIST,need,digest=(E[k] for k in
    ('ROOT','HAL','XCODE','BUILD','BINARY','PLIST','need','digest'))
ARCHIVE='XnuAudio-arm64e-cross.tar.gz'
TRANSPORT='arm64e bundle, cross-linked offline'
LD_SHA='a0752a108b884d599874e9e5781739f56cc60896af069bad0fe17bffba7b9e17'
KC='6451037fd979f9a66ea8dcdfd7458e0200a546a19c39632dc0b6daacb6a74bb4'
MODULE='2157247aba21c02d96500ffe603ed9442010b7279bd34fae04742ebf6deba01d'
OBJECT='0c961c623f9b22cca609349431bfbeb65c838ac3ee60de39e4078b521446d041'
FRAMEWORKS=['CoreAudio','CoreFoundation','IOKit']
RECIPE=['-arch','arm64e','-bundle','-platform_version','macos','26.0','26.1',
        '-exported_symbol','_XnuAudio_Create',*(arg for f in FRAMEWORKS for arg in ('-framework',f)),'-lSystem']


def encoded(data):
    return (json.dumps(data,sort_keys=True,indent=2)+'\n').encode()


def pairing(source,publication,desk,joint):
    kc=json.loads((desk/'pair/audio-desktop.json').read_bytes())
    host=json.loads((desk/'host/compatibility.json').read_bytes())
    bridge=json.loads((joint/'joint.json').read_bytes())
    need(kc['schema']=='audio-desktop-offline-v1' and kc['kc']==host['kc']==KC==digest(desk/'pair/kc.bin')
         and sha256((desk/'host/xnu.ko').read_bytes()).hexdigest()==host['module']['sha256']==MODULE
         and host['hal_object']==OBJECT,'desktop artifact mismatch')
    need(host['publication']==publication and source==host['hal']
         and kc['personality']['XnuShm']==publication['service'],'different HAL or XnuShm provider')
    names=('display-bridge','yudi-native-display')
    need(host['joint']==bridge['artifacts']=={n:digest(joint/n) for n in names}
         and host['owner']==bridge['owner'] and bridge['parents']['current_kc_without_audio']==kc['power']
         and all(x['installable'] is False and x['deployed'] is False for x in (kc,host,bridge)),
         'mismatched audio or owner')
    return dict(kc=KC,module=MODULE,object=OBJECT,bridge=host['joint'],owner=host['owner'],
                service=publication['service'],driver=kc['objects']['audio'],upstream=source['upstream'])


def sources(upstream):
    refs={'upstream/'+name:upstream/name for name in XCODE['LICENSES']}
    for name in BUILD['INPUTS']:
        rel='tools/hosted/xnu-sound/'+name
        refs['upstream/'+rel]=upstream/rel
    for p in (HAL/'build.py',HAL/'verify.py',HAL/'XnuAudio.patch',HERE/'build.py',HERE/'evidence.py'):
        refs[str(p.relative_to(ROOT))]=p
    return {n:p.read_bytes() for n,p in refs.items()}


def pack(path,files):
    # Preserve the executable mode without embedding user IDs, names or mtimes.
    with path.open('xb') as raw, GzipFile(filename='',fileobj=raw,mode='wb',mtime=0) as gz:
        with tarfile.open(mode='w',fileobj=gz,format=tarfile.USTAR_FORMAT) as tar:
            for name,body in sorted(files.items()):
                member=tarfile.TarInfo(name)
                member.size=len(body)
                member.mode=0o755 if name==BINARY else 0o644
                tar.addfile(member,BytesIO(body))


def unpack(path,files):
    allowed=set(files)|{BINARY,PLIST,'hal.json','inspection.json'}
    result={}
    with tarfile.open(path,'r|gz') as tar:
        for f in tar:
            need(f.name in allowed and f.name not in result and f.isreg() and not f.linkname and
                 f.mode==(0o755 if f.name==BINARY else 0o644) and 0<f.size<=2**20,
                 'unapproved or invalid archive member')
            result[f.name]=tar.extractfile(f).read()
    need(set(result)==allowed and all(result[k]==v for k,v in files.items()),'wrong source or member list')
    return result


def sums(folder):
    return ''.join(digest(folder/n)+'  '+n+'\n' for n in (ARCHIVE,'inspection.json'))


def check(folder,refs,pair,source,work):
    need({f.name for f in folder.iterdir()}=={ARCHIVE,'inspection.json','SHA256SUMS'} and
         all(f.is_file() and not f.is_symlink() for f in folder.iterdir()),'unexpected delivery')
    need((folder/'SHA256SUMS').read_text()==sums(folder),'changed delivery checksum')
    raw=unpack(folder/ARCHIVE,refs)
    report=json.loads(raw['inspection.json'])
    record=json.loads(raw['hal.json'])
    need((folder/'inspection.json').read_bytes()==raw['inspection.json'] and report['desktop']==pair
         and report['installable'] is False and report['loaded'] is False,'desktop pairing changed')
    need(record['stage']==TRANSPORT and all(record.get(k)==v for k,v in source.items())
         and record['object']==OBJECT and record['linker']==LD_SHA and record['recipe']==RECIPE
         and record['artifact']==sha256(raw[BINARY]).hexdigest()
         and record['plist']==sha256(raw[PLIST]).hexdigest(),'inconsistent bundle identity')
    # Reinspect the packed bytes, never execute them or unpack arbitrary paths.
    binary=work/'packed-binary'
    plist=work/'packed-plist'
    binary.write_bytes(raw[BINARY])
    plist.write_bytes(raw[PLIST])
    evidence=E['verify'](binary,plist,pair['service'],record['object_imports'])
    need(evidence==report['bundle'] and report['hal']==record,'different linked or stored bundle')
    print('arm64e bundle',evidence['binary'],len(evidence['providers']),'imports',
          len(evidence['callbacks']),'callbacks, archive',digest(folder/ARCHIVE))


def link(tool,sdk,sound,work,pair,source,refs):
    need(digest(tool)==LD_SHA,'expected conda-forge ld64_osx-arm64 956.6 llvm21_1_he9ccf5d_7')
    need(sdk.name=='MacOSX26.1.sdk','use the paired SDK')
    stub_names=['usr/lib/libSystem.tbd','usr/include/mach-o/fixup-chains.h']
    stub_names.extend('System/Library/Frameworks/'+name+'.framework/'+name+'.tbd' for name in FRAMEWORKS)
    stubs={name:digest(sdk/name) for name in stub_names}
    # The official build recipe compiles the real patched translation unit.
    # Match its relocatable object to the independent desktop receipt.
    obj=work/'objects'
    BUILD['build'](sound,obj,sdk,None,'clang-21','llvm-nm-21')
    metadata=json.loads((obj/'hal.json').read_bytes())
    need(metadata['artifact']==digest(obj/'XnuAudio.o')==OBJECT and
         all(metadata.get(k)==v for k,v in source.items()),'different HAL source or object')
    binary=work/BINARY
    binary.parent.mkdir(parents=True)
    sp.run([tool,*RECIPE,'-syslibroot',sdk,obj/'XnuAudio.o','-o',binary],cwd=work,check=True)
    need(binary.stat().st_mode & 0o100,'nonexecutable linker output')
    evidence=E['verify'](binary,obj/'Info.plist',pair['service'],metadata['imports'])
    record=dict(source,stage=TRANSPORT,object=OBJECT,artifact=digest(binary),linker=LD_SHA,
                sdk_inputs=stubs,recipe=RECIPE,object_imports=metadata['imports'])
    report=dict(schema='rec-cross-hal-v1',hal=record,bundle=evidence,desktop=pair,
                installable=False,loaded=False)
    result=work/'delivery'
    result.mkdir(mode=0o700)
    (result/'inspection.json').write_bytes(encoded(report))
    pack(result/ARCHIVE,{**refs,BINARY:binary.read_bytes(),PLIST:(obj/'Info.plist').read_bytes(),
                         'hal.json':encoded(record),'inspection.json':encoded(report)})
    (result/'SHA256SUMS').write_text(sums(result))
    return result


def main(args):
    dest=args.output.resolve()
    need(not args.output.is_symlink() and ROOT/'out' in dest.parents and
         not any(dest.is_relative_to(p) for p in (args.upstream,args.desktop,args.joint)),
         'choose a separate out/ path')
    if args.mode=='link':
        need(not dest.exists(),'use a fresh delivery destination')
        dest.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as t:
        work=Path(t)
        source,pub=XCODE['source_pair'](args.upstream,work)
        pair=pairing(source,pub,args.desktop,args.joint)
        refs=sources(args.upstream)
        folder=dest
        if args.mode=='link':
            folder=link(args.ld,args.sdk,args.upstream/'tools/hosted/xnu-sound',work,pair,source,refs)
        check(folder,refs,pair,source,work)
        if folder!=dest:
            folder.rename(dest)


if __name__=='__main__':
    cli=ArgumentParser(description=__doc__)
    subs=cli.add_subparsers(dest='mode',required=True)
    for mode in ('link','verify'):
        part=subs.add_parser(mode)
        for name in (['upstream','desktop','joint']+(['sdk','ld'] if mode=='link' else [])):
            part.add_argument(name,type=lambda p:Path(p).resolve())
        part.add_argument('output',type=Path)
    main(cli.parse_args())
