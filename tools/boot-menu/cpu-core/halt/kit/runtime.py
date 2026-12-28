#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project one private offline 1b570cd7 diagnostic kit. Never install or boot it."""
import argparse
import gzip
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import tarfile
import tempfile

HERE=Path(__file__).resolve().parent
TRACE=runpy.run_path(str(HERE.parent/'trace/pair.py'))
ROOT=TRACE['K']['ROOT']
STAGED=runpy.run_path(str(HERE.parents[1]/'staged.py'))
OUT=ROOT/'out/rec-halt-kit-1228'
BASE=ROOT/'out/rec-fki-timing-1228/paired'
OLD=BASE/'prepared'
INSTALL=BASE/'installer'
RAM=ROOT/'out/rec-airfix-1228/native/image'
PAIR=TRACE['OUT']/'paired'
SOURCE=OLD/'kit-1b570cd7e1852319.tar.gz'
OLD_SHA='d7847c4675536e262f1dc2e4cfa2413de49fd75f41a2e346c27474e6678035e8'
OLD_START='1b570cd7e1852319133b60e639b8b272e988671f7821412a50148b41bad6889f'
OLD_KC=TRACE['PRIOR']['HEAD']
NEW_KC=TRACE['KC']
PAIR_HASH='ed85e4ccde30a595614ee451f7c17ca7daff580213d88a4b66d728793d0b0c13'
TARGET='8134057cd16c4842ee67889403fe4488b4cd2131b8731b88379a63a9acaf33ed'
BUNDLE='29b2f6847c212af20d90ff70343b001d87358290ba14625fdb7461ca60418bee'
RECOVERY='917d5ad61f904a21f902dcd685fcbb43ed2d81d9385a4bd9cca997d8570d9b83'
RAM_LAUNCH='3f9e14d51463d1f8aa13e9221022ac278249fc5540ba29f310c512ed71548719'
MODULE='7a95182f3dcaf962b1c3c463b2076f73ae1543f0c56294442551185c3e65ee03'
TAB='48189694660a7a2c28b96e3addc8d9c90b1944ba13e250829d750260885a2389'
FW='firmware/kc.bin'
PROBE='boot-probe.sh'
RECEIPT='REC-INPUT.json'
LIST='sha256.installed'
START='start.sh'
CHANGES={FW,PROBE,RECEIPT,LIST,START}
META={PROBE,RECEIPT,LIST,START,'start-main.sh','REC-INPUT.sha256'}
need=TRACE['need']


def enc(value):
    return (json.dumps(value,sort_keys=True,indent=2)+'\n').encode()


def sha(data):
    return sha256(data).hexdigest()


def digest(path):
    need(path.is_file() and path.resolve()==path,'untrusted path')
    value=sha256()
    with path.open('rb') as f:
        for buf in iter(lambda:f.read(1<<20),b''):
            value.update(buf)
    return value.hexdigest()


def pin(path,expected):
    need(digest(path)==expected,'wrong '+path.name)


def controls():
    pin(INSTALL/'SHA256SUMS',TAB)
    pin(INSTALL/'prepare.py','ec8b7ecce17e6d93716945151b28851c34a2cee7822ec257bb3b51cf3b696cf1')
    api=runpy.run_path(str(INSTALL/'prepare.py'))
    api['verify'](INSTALL)
    pin(SOURCE,OLD_SHA)
    pin(OLD/'recovery.sh','bd572659bcc852903e41c4d17906cb62ea4759375496c9e26e62df68f81d06c5')
    pin(PAIR/'pair.json',PAIR_HASH)
    TRACE['check_code'](PAIR/'kernel-k27.macho',PAIR/'kc.bin')
    pair=json.loads((PAIR/'pair.json').read_bytes())
    need(pair['baseline_kc']==OLD_KC and pair['kc']==NEW_KC and
         pair['kernel']==TRACE['IMAGE'] and not pair['ast_recheck'] and
         pair['profile']=='fki-loans-v1' and pair['baseline_kernel']==TRACE['K']['ACTIVE'],
         'not the trace-only pair')
    pin(RAM/'recovery.img',RECOVERY)
    launcher=RAM/'kit/device/xiaomi/yudi/recovery/root/system/bin/yudi-recovery.sh'
    pin(launcher,RAM_LAUNCH)
    code=launcher.read_text()
    need(code.count(OLD_KC)==1 and
         ('if [ "$ordered" != no ]; then\n    switch_require "$release/firmware/kc.bin" '+OLD_KC+'\n') in code
         and 'report=$(sh "$release/start.sh" --check recovery) || error preflight' in code,
         'unknown recovery pairing contract')
    local=runpy.run_path(str(INSTALL/'rec/tools/boot-menu/rec-local.py'))
    info=local['check_pair'](RAM,OLD)
    need(info['recovery']==RECOVERY and info['archive']==SOURCE.name and info['files']==80
         and info['ramdisk']==18 and info['approval']=='two-open' and info['desktop']=='desktop-family-v1',
         'wrong control pair')
    return api,info


def members(reader):
    names=set()
    for item in reader:
        name=item.name.removeprefix('./')
        need((name=='.' and item.isdir()) or
             (name not in ('COPY-FROM','.') and re.fullmatch(r'[A-Za-z0-9@_./+-]+',name) and
              all(p not in ('','.','..') for p in name.split('/'))),'bad archive path')
        need(item.isfile() or item.isdir(),'links, devices or unknown files are forbidden')
        need(name not in names and item.uid==item.gid==0 and item.mode in (0o600,0o700,0o644,0o755),
             'duplicate, wrong owner or unexpected mode')
        names.add(name)
        if item.isfile():
            need(0<item.size<=(260<<20) and (name not in META or item.size<=1<<20),
                 'unexpected member size')
        yield name,item


def read(path):
    contents,hashes,layout={},{},{}
    with tarfile.open(path,'r|gz') as reader:
        for name,item in members(reader):
            layout[name]=(item.type,item.mode,item.uid,item.gid)
            if item.isdir():
                continue
            h=sha256()
            with reader.extractfile(item) as src:
                if name in META:
                    contents[name]=src.read()
                    h.update(contents[name])
                else:
                    for part in iter(lambda:src.read(1<<20),b''):
                        h.update(part)
            hashes[name]=h.hexdigest()
    need(len(hashes)==82 and contents.keys()==META and FW in hashes,'bad runtime inventory')
    return contents,hashes,layout


def swap(data,old,new):
    need(old!=new and data.count(old.encode())==1,'missing or repeated binding')
    return data.replace(old.encode(),new.encode())


def project(old,orig):
    need(orig[FW]==OLD_KC and orig[START]==OLD_START and orig['modules/xnu.ko']==MODULE,
         'not the eight-core control')
    data=json.loads(old[RECEIPT])
    need(data['kc_sha256']==data['desktop']['kc_sha256']==data['switch']['kc']==OLD_KC
         and data['switch']['launcher']==RAM_LAUNCH and data['recovery_sha256']==RECOVERY
         and data['desktop']['schema']=='desktop-family-v1' and old[RECEIPT]==enc(data),
         'wrong source family')
    # Never advertise the old dual-AP approval for a trace KC. Its unchanged
    # ramdisk will reject switch-check and switch-run before taking any ticket.
    data.pop('switch')
    data['desktop'].update(schema='desktop-halt-trace1',kc_sha256=NEW_KC,receipt_sha256=PAIR_HASH)
    data.update(kc_sha256=NEW_KC,halt_trace=dict(schema='rec-halt-trace1',pair=PAIR_HASH,
        kernel=TRACE['IMAGE'],parent_kc=OLD_KC,parent_launcher=OLD_START,
        parent_receipt=orig[RECEIPT],ordered_wifi=False))
    files=dict(old)
    files[RECEIPT]=enc(data)
    files[PROBE]=swap(old[PROBE],OLD_KC,NEW_KC)
    hashes=dict(orig)
    hashes[FW]=NEW_KC
    table=old[LIST]
    for name in [FW,RECEIPT,PROBE]:
        if name!=FW:
            hashes[name]=sha(files[name])
        table=swap(table,orig[name]+'  '+name+'\n',hashes[name]+'  '+name+'\n')
    files[LIST]=table
    hashes[LIST]=sha(table)
    files[START]=swap(files[START],orig[LIST],hashes[LIST])
    hashes[START]=sha(files[START])
    return files,hashes


def validate(old,new):
    base,orig,layout=old
    data,files,current=new
    expected,pins=project(base,orig)
    need(layout==current and orig.keys()==files.keys() and
         {k for k in files if files[k]!=orig[k]}==CHANGES,'unexpected payload delta')
    need(data==expected and files==pins and all(sha(data[k])==files[k] for k in data),
         'diagnostic payload mismatch')
    need(files['firmware/trustcache.bin']==orig['firmware/trustcache.bin'] and
         files['guest/yudi-payload.img']==orig['guest/yudi-payload.img'] and
         files['WORK-DISK']==orig['WORK-DISK'],'cannot restore previous guest')
    result=STAGED['binding'](files,{k:b.decode() for k,b in data.items()},pins[START],
                             dict(cpus=8,cpu_first=0))
    need(result['module']==MODULE and result['kc']==NEW_KC and result['checked']==80,
         'unexpected load chain')
    return result


def write_archive(path,files):
    # Stream the original release. Never extract a path from the tar on the host.
    with tarfile.open(SOURCE,'r|gz') as inp, path.open('xb') as fp, \
         gzip.GzipFile(fileobj=fp,filename='',compresslevel=1,mtime=0,mode='wb') as gz, \
         tarfile.open(fileobj=gz,mode='w|',format=tarfile.PAX_FORMAT) as out:
        for name,item in members(inp):
            item.mtime=0
            item.pax_headers={}
            if item.isdir():
                out.addfile(item)
                continue
            if name==FW:
                source=(PAIR/'kc.bin').open('rb')
            elif name in CHANGES:
                source=io.BytesIO(files[name])
            else:
                source=inp.extractfile(item)
            if name in CHANGES:
                item.size=(PAIR/'kc.bin').stat().st_size if name==FW else len(files[name])
            with source:
                out.addfile(item,source)


def config(launcher):
    return f'revision=kit-{launcher[:16]}\nlauncher_sha256={launcher}\n'


def transfer(folder,launcher,archive,api,work):
    need(archive.name=='kit-'+launcher[:16]+'.tar.gz','wrong kit name')
    ref=work/'reference'
    ref.mkdir()
    (ref/'candidate.conf').write_text(config(launcher))
    # Generate the expected controls in private scratch only. Never execute
    # material from the checked archive or the candidate control directory.
    shutil.copyfile(archive,ref/archive.name)
    api['recovery_commands'](ref,launcher)
    need({p.name for p in folder.iterdir()}=={p.name for p in ref.iterdir()},
         'unexpected handoff files')
    for file in ref.iterdir():
        pin(folder/file.name,digest(file))


def check(folder,api,info,old,temporary):
    data,files=project(*old[:2])
    launcher=files[START]
    archive=folder/('kit-'+launcher[:16]+'.tar.gz')
    need(launcher==TARGET,'not the recorded trace launcher')
    pin(archive,BUNDLE)
    transfer(folder,launcher,archive,api,temporary)
    result=validate(old,read(archive))
    # Use the real module checker in a closed local directory, never activate.
    runtime=temporary/'runtime'
    runtime.mkdir()
    (runtime/START).write_bytes(data[START])
    api['verify_selection'](INSTALL,runtime,temporary,'kit-'+launcher[:16],config(launcher))
    return dict(schema='rec-halt-private1',base=dict(launcher=OLD_START,kc=OLD_KC,archive=OLD_SHA),
                paired=PAIR_HASH,archive=digest(archive),recovery=info['recovery'],
                ramdisk=info['ramdisk'],load=result,ordered_wifi=False,
                delta=sorted(CHANGES),installed=False)


def run(dest,verify):
    need(dest.resolve()==dest and dest.parent==OUT and
         (dest.is_dir() if verify else not os.path.lexists(dest)),'wrong output')
    OUT.mkdir(parents=False,exist_ok=True,mode=0o700)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        work=Path(tmp)
        tempfile.tempdir=tmp
        os.environ['TMPDIR']=tmp
        api,info=controls()
        old=read(SOURCE)
        files,hashes=project(*old[:2])
        launcher=hashes[START]
        folder=dest/'prepared' if verify else work/'result/prepared'
        if not verify:
            folder.mkdir(parents=True)
            archive=folder/('kit-'+launcher[:16]+'.tar.gz')
            write_archive(archive,files)
            (folder/'candidate.conf').write_text(config(launcher))
            api['recovery_commands'](folder,launcher)
        result=check(folder,api,info,old,work)
        receipt=folder.parent/'runtime.json'
        if verify:
            need(receipt.resolve()==receipt and receipt.read_bytes()==enc(result),'receipt drift')
        else:
            receipt.write_bytes(enc(result))
            need(not os.path.lexists(dest),'output occupied')
            folder.parent.rename(dest)
        print('OFFLINE_ONLY',launcher,result['archive'],flush=True)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output',type=Path)
    cli.add_argument('--check',action='store_true')
    args=cli.parse_args()
    os.umask(0o077)
    run(args.output.absolute(),args.check)
