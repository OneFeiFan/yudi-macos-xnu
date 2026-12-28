#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline, incremental REC image assembly. Guest/installer pairing is a separate step."""
from hashlib import sha256
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess as sp
from tempfile import TemporaryDirectory

MENU = Path(__file__).resolve().parents[1]
ROOT = MENU.parents[1]
FOX = Path(os.getenv('YUDI_JOINT_FOX', ROOT.parent/'yudi-orangefox/orangefox_16')).resolve()
OBJECTS = Path(os.getenv('YUDI_JOINT_OBJECTS', ROOT/'out/fox-image-1227/candidate/objects')).resolve()
PREFIX = 'device/xiaomi/yudi/recovery/root/'
PRIOR = '68ed03c795a961a8f5bdbbf7e83526cce87516dfb1da1ec32dc29914da2c75d0'
BASE_SUM = 'c202765f07bd79ca9a045dcf2c10b7b1d6f53ba0ff133e1de7039968b8d33b06'
BASE_CPIO = 'c05837989e22d16819b5093ad41b702948709097960faecf1c4376ec3e93a5f6'
TOP = ('recovery.img','kit/SHA256SUMS','ramdisk.sha256')
API = runpy.run_path(str(MENU/'input-pair.py'))
need, digest, checksums = (API[k] for k in ('require','sha','checksums'))
NAMES = (*API['RAM_FILES'], *API['PICK_FILES'], API['OFFER'], *API['FIRST'])


def table(path, entries):
    path.write_text(''.join(h+'  '+name+'\n' for name,h in entries.items()))


def validate(folder, original=False):
    if original:
        need(digest(folder/'SHA256SUMS')==BASE_SUM,'different session image set')
    sums=checksums(folder/'SHA256SUMS',TOP)
    need(all(digest(folder/name)==h for name,h in sums.items()), 'stale image manifest')
    need(not original or sums[TOP[0]]==PRIOR,'incorrect recovery')
    ram=checksums(folder/'ramdisk.sha256',NAMES)
    recipe=runpy.run_path(str(MENU/'recovery-kit.py'))
    kit=folder/'kit'
    items=checksums(kit/'SHA256SUMS',API['kit_names'](recipe))
    files=set()
    need(kit.resolve()==kit and kit.is_dir(), 'linked kit')
    for f in kit.rglob('*'):
        need(not f.is_symlink() and (f.is_file() or f.is_dir()), 'special kit entry')
        if f.is_file():
            files.add(str(f.relative_to(kit)))
    need(files==set(items)|{'SHA256SUMS'}, 'unlisted kit entry')
    for name,sha in items.items():
        need(digest(kit/name)==sha,'stale kit member '+name)
        if name.startswith(PREFIX):
            need(ram[name[len(PREFIX):]]==sha,'kit and ramdisk differ '+name)
    return sums,ram,items


def delta(replacements,ram):
    need(type(replacements) is dict and replacements and set(replacements)<=set(ram),
         'expected known CPIO paths')
    for value in replacements.values():
        need(type(value) is bytes and 0<len(value)<16*1024*1024, 'invalid CPIO payload')
    changes={n:sha256(v).hexdigest() for n,v in replacements.items()}
    need(any(ram[n]!=h for n,h in changes.items()),'no changed input')
    return {n:h for n,h in changes.items() if ram[n]!=h}


def cpio(before,after,original,changes,payloads):
    # Reuse the NEW member mechanism in a private reader namespace. It hashes
    # *every* unchanged byte as well as the changed members' names and metadata.
    recipe=MENU/'storage/first/pair.py'
    need(digest(recipe)=='ff579d450b5b6f02e189b8490387098473b22e90db90b6cd05afa1b86b4d90d2',
         'changed newc reader')
    reader=runpy.run_path(str(recipe))['cpio']
    reader.__globals__['NEW']=dict(changes)
    proof=reader(before,original,dst=after,replacement=payloads)
    after.seek(0)
    need(reader(after,changes)==proof,'changed untargeted CPIO contents')
    return proof


def check_members(stream,expected):
    stream.seek(0)
    contents=API['cpio_files'](stream,tuple(expected))
    need({n:sha256(data).hexdigest() for n,data in contents.items()}==expected,
         'ramdisk manifest differs from archive')
    stream.seek(0)


def rewrite(base,tmp,result,original,items,changes,payloads,env):
    shutil.copytree(base/'kit',result/'kit')
    kit=items.copy()
    for name in changes:
        key=PREFIX+name
        if key in kit:
            (result/'kit'/key).write_bytes(payloads[name])
            kit[key]=changes[name]
    table(result/'kit/SHA256SUMS',kit)
    table(result/'ramdisk.sha256',original|changes)
    with (base/'recovery.img').open('rb') as src:
        head=src.read(4096)
        size=struct.unpack_from('<I',head,12)[0]
        need(0<size<104857600-4096,'bad recovery length')
        with (tmp/'source.cpio').open('xb') as out:
            sp.run(['lz4','-dc'],input=src.read(size),stdout=out,env=env,check=True)
    need(digest(tmp/'source.cpio')==BASE_CPIO,'different base CPIO')
    with (tmp/'source.cpio').open('rb') as raw, (tmp/'ramdisk.cpio').open('x+b') as out:
        check_members(raw,original)
        proof=cpio(raw,out,original,changes,payloads)
        need(proof['entries']==4422,'unexpected entry count')
        check_members(out,original|changes)
    return proof


def package(base,tmp,result,env):
    # Exact tools and build options of storage/first/image.sh. Use only the
    # image stage: no staging, execution or policy checks of a guest installer.
    tools={
        MENU/'repack-panel.sh':'faa01f73468c27956d2994df5ead6428968447aa4fb87778f0f07f17b239266f',
        MENU/'check-ramdisk.py':'cae584c90c803e4ed0a9e916a92b1901f26d35a341a7bc04228c76587985d573',
        FOX/'external/avb/test/data/testkey_rsa4096.pem':'6a224754880a57ab9cbd308267cd157d94cf05a1c8cb851aec4090e045d24121',
        FOX/'external/avb/avbtool.py':'e5a664a38db623da00f080219bc0ee60a640a9dc4a872803616fae4938ac749b',
        FOX/'system/tools/mkbootimg/mkbootimg.py':'37d84b3d162e0bc62e36c1f4e1c63c85ea0caa9f29be023eb2f8efe006ad948c',
        FOX/'system/tools/mkbootimg/unpack_bootimg.py':'a9d260978a63bd06a24b6347e7dee8a28ff96639793caea15dff6aa491316308',
        OBJECTS/'host/linux-x86/bin/lz4':'0ac536a55233f8ad15e7bf136963ca6b9d3e217f993b8897aed9baaaeec348a9',
        OBJECTS/'target/product/yudi/build_fingerprint.txt':'dc9c5465a24acab38e10fefa95231d57cd85ecbb49cecb0035d8fd311fa80236',
    }
    for name,sha in tools.items():
        need(digest(name)==sha,'changed image tool '+str(name))
    cmd='\n'.join((MENU/'repack-panel.sh').read_text().splitlines()[255:275])+'\n'
    # Compare the original salt too. Only lengths, offset and digest may differ.
    cmd=cmd.replace('"$prod/recovery.img"','"$orig/recovery.img"').replace('Size:|Salt:|Digest:', 'Size:|Digest:')
    script=r'''set -euo pipefail
umask 077
here=$1 orig=$2 tmp=$3 base=$4 obj=$5
avb=$base/external/avb
mk=$base/system/tools/mkbootimg
key=$avb/test/data/testkey_rsa4096.pem
bin=$obj/host/linux-x86/bin
prod=$obj/target/product/yudi
python3 -B "$avb/avbtool.py" verify_image --image "$orig/recovery.img" --key "$key"
nice -n 15 "$bin/lz4" -l -12 --favor-decSpeed < "$tmp/ramdisk.cpio" > "$tmp/ramdisk"
''' + cmd + 'lz4 -dc "$tmp/check/ramdisk" | cmp - "$tmp/ramdisk.cpio"\n'
    sp.run(['bash','-c',script,'joint-day',MENU,base,tmp,FOX,OBJECTS],cwd=tmp,env=env,check=True)
    def fixed_header(p):
        with p.open('rb') as f:
            head=f.read(4096)
        return head[:12]+head[16:]
    image=tmp/'recovery.img'
    need(image.stat().st_size==104857600 and
         fixed_header(base/'recovery.img')==fixed_header(image), 'different REC v4 header')
    image.rename(result/'recovery.img')


def assemble(base: Path, output: Path, replacements: dict[str,bytes]) -> dict:
    """Build an unpublished, image-only REC candidate from the b87b688d base."""
    base=Path(base).absolute()
    output=Path(output).absolute()
    need(base.resolve()==base and base.is_dir() and output==output.resolve() and
         ROOT/'out' in output.parents and base not in output.parents and
         not os.path.lexists(output),'use a fresh output under out/')
    old,ram,items=validate(base,original=True)
    payloads=replacements.copy() if type(replacements) is dict else None
    changes=delta(payloads,ram)
    output.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as scratch:
        tmp=Path(scratch)
        result=tmp/'image'
        result.mkdir(mode=0o700)
        env=dict(os.environ,TMPDIR=scratch,PYTHONDONTWRITEBYTECODE='1',LC_ALL='C.UTF-8')
        proof=rewrite(base,tmp,result,ram,items,changes,payloads,env)
        package(base,tmp,result,env)
        table(result/'SHA256SUMS',{n:digest(result/n) for n in TOP})
        sums,final,newkit=validate(result)
        need(final==ram|changes and newkit=={k:changes.get(k[len(PREFIX):],v) if k.startswith(PREFIX)
             else v for k,v in items.items()}, 'unexpected output delta')
        report=dict(recovery=sums['recovery.img'], previous=old['recovery.img'], changes=changes,
                    cpio=digest(tmp/'ramdisk.cpio'), ramdisk=final, proof=proof,
                    kit=sums['kit/SHA256SUMS'], manifest=digest(result/'SHA256SUMS'),
                    deployed=False, paired=False)
        need(not os.path.lexists(output),'output changed during build')
        result.rename(output)
        return report
