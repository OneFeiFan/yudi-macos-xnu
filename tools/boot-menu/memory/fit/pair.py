#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Private yudi REC engineering set only, no flash, signing or slot selection."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import struct
import tarfile
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
HOST=runpy.run_path(str(HERE/'module.py'))
OUT,sha,check=HOST['OUT'].resolve(),HOST['sha'],HOST['check']
BASE=runpy.run_path(str(OUT.parent/'tools/yudi_boot_profiles.py'))
PAIR=BASE['PAIRS']['device-20261212']
ALIGN,PAGE=BASE['aligned'],BASE['PAGE']
IMAGE='89829edda3db334ec2743d43a00a47129a832955cbc117dc5ae0b2606801f145'
MODULE='dcc64878e61efb98d398ac81e94c65677949c6c2fac6a1eb11fb54626d4c48b0'
ABI='20beed8b58383a2498f5ceb8e460f8b37505c52176bf10136c96e2aa9ecda08d'


def parts(src):
    check(len(src)==BASE['SIZE'] and src[:8]==b'ANDROID!' and
          struct.unpack_from('<I',src,40)[0]==4 and
          struct.unpack_from('<I',src,20)[0]==1584 and not any(src[BASE['CMD']]),
          'need a zero-reservation boot v4')
    ks,rs=struct.unpack_from('<II',src,8)
    ram=PAGE+ALIGN(ks)
    check(ks and rs and struct.unpack_from('<I',src,1580)[0]==PAGE and
          ram+ALIGN(rs)+PAGE<=len(src) and not any(src[PAGE+ks:ram]) and
          not src[ram+rs:].strip(b'\0'),'unexpected padding, signature, or trailer')
    check(sha256(src[ram:ram+rs]).hexdigest()==BASE['RAMDISK'],'different ramdisk')
    return src[:PAGE],src[PAGE:PAGE+ks],src[ram:ram+rs]


def assemble(old,kernel):
    check(sha256(old).hexdigest()==PAIR['android'] and sha256(kernel).hexdigest()==IMAGE,
          'requires reviewed yudi base and exact FIT1 Image')
    head,prev,rd=parts(old)
    check(sha256(prev).hexdigest()==PAIR['kernel'] and kernel[56:60]==b'ARMd' and
          b'Linux version 5.10.272 ' in kernel and b'YUDI_FKI_FIT1 rc=' in kernel,
          'unexpected input kernel')
    newhead=head[:8]+struct.pack('<I',len(kernel))+head[12:]
    new=(newhead+kernel.ljust(ALIGN(len(kernel)),b'\0')+rd).ljust(BASE['SIZE'],b'\0')
    check(parts(new)==(newhead,kernel,rd),'boot round trip')
    return new


def files(archive):
    entries={}
    data={}
    with tarfile.open(archive,'r|gz') as t:
        for f in t:
            name=f.name.removeprefix('./')
            if f.isdir():
                continue
            check(f.isfile() and 0<f.size<=270733456 and name not in entries and
                  not Path(name).is_absolute() and '..' not in Path(name).parts,
                  'unexpected member')
            b=t.extractfile(f).read()
            entries[name]=(f.mode,sha256(b).hexdigest())
            if name in ('start.sh','sha256.installed','REC-INPUT.json','boot-probe.sh'):
                data[name]=b
    check(len(entries)==82,'runtime member count')
    return entries,data


def delta(control,candidate):
    check(sha(control)=='d7847c4675536e262f1dc2e4cfa2413de49fd75f41a2e346c27474e6678035e8'
          and control.name=='kit-1b570cd7e1852319.tar.gz','wrong control name')
    a,ad=files(control)
    b,bd=files(candidate)
    check(a.keys()==b.keys() and all(a[k][0]==b[k][0] for k in a),'runtime file set')
    check(a['modules/xnu.ko'][1]==HOST['CONTROL_MODULE'] and
          b['modules/xnu.ko'][1]==MODULE,'wrong module pair')
    expect={'start.sh','sha256.installed','boot-probe.sh','REC-INPUT.json','modules/xnu.ko'}
    check({k for k in a if a[k]!=b[k]}==expect,'unexpected runtime change')
    for name in ('boot-probe.sh','REC-INPUT.json','sha256.installed','start.sh'):
        expected=ad[name]
        for changed in ('modules/xnu.ko','boot-probe.sh','REC-INPUT.json','sha256.installed'):
            expected=expected.replace(a[changed][1].encode(),b[changed][1].encode())
        check(expected==bd[name],'unexpected non-digest change '+name)
    return dict(runtime_entries=len(a)-2,changed=sorted(expect-{'start.sh','sha256.installed'}),
                guest=b['firmware/kc.bin'][1],launcher=b['start.sh'][1])


def pair(old,base,root):
    oldkit,=(base/'prepared').glob('kit-*.tar.gz')
    kit,=(root/'prepared').glob('kit-*.tar.gz')
    report=delta(oldkit,kit)
    ack=root/'ack'
    info=HOST['paired'](ack,base/'installer/modules/Module.symvers')
    check(info['image']==IMAGE and info['kmi']==ABI,'unreviewed image or KMI')
    receipt=json.loads((root/'driver/fit-module.json').read_text())
    check(receipt['host']==info and receipt['module']==MODULE and
          sha(root/'driver/xnu.ko')==MODULE and sha(root/'installer/rec-wlan/xnu.ko')==MODULE
          and sha(root/'installer/modules/Module.symvers')==ABI,'different installer pair')
    with TemporaryDirectory(dir=root) as d:
        n=HOST['verify'](base/'installer/rec-wlan/xnu.ko',root/'driver/xnu.ko',info['crc'],Path(d))
    check(n==105 and kit.name=='kit-'+report['launcher'][:16]+'.tar.gz',
          'wrong launcher or module')
    check(BASE['inspect'](old,'android')=='device-20261212','original profile mismatch')
    image=assemble(old.read_bytes(), (ack/'out/dist/Image').read_bytes())
    evidence=dict(report,host=info,installer=sha(root/'installer/SHA256SUMS'),
                  control=PAIR['android'],kit=sha(kit),module=MODULE,
                  boot=sha256(image).hexdigest(),ramdisk=BASE['RAMDISK'],
                  deployed=False,version='rec-fit-pair-v1')
    return image,evidence


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('old',type=Path)
    p.add_argument('control',type=Path)
    p.add_argument('work',type=Path)
    args=p.parse_args()
    root=args.work.resolve()
    check(root.is_relative_to(OUT) and not (root/'pair').exists(),'new pair under out/ only')
    image,report=pair(args.old,args.control.resolve(),root)
    with TemporaryDirectory(dir=root) as tmp:
        target=Path(tmp)/'pair'
        target.mkdir(mode=0o700)
        file=target/'boot.img'
        file.write_bytes(image)
        check(sha(file)==report['boot'],'boot readback')
        (target/'pair.json').write_text(json.dumps(report,sort_keys=True,indent=2)+'\n')
        target.rename(root/'pair')
    print(json.dumps(report,sort_keys=True))
