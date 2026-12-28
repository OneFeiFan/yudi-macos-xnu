#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run REC's selector, rollback, disk and boot checks with private builds in a local namespace.

No live ADB, device mounts or insmod. Only the ephemeral data and simulated sysfs trees are writable
outside the namespace. The boot files are read-only regular images. Their contents
and the running kernel's notes are checked independently by the real probe.
"""
import argparse
import json
from pathlib import Path
import re
import runpy
import struct
import subprocess as sp
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
TOOLS=ROOT/'tools'
sys.path.insert(0,str(TOOLS/'installer'))
from runtime_update import delta

K=runpy.run_path(str(TOOLS/'boot-menu/memory/fit/start/kit.py'))
PAIR=runpy.run_path(str(TOOLS/'boot-menu/input-pair.py'))
OLD='1b570cd7e1852319133b60e639b8b272e988671f7821412a50148b41bad6889f'
OLD_KIT='d7847c4675536e262f1dc2e4cfa2413de49fd75f41a2e346c27474e6678035e8'
NEW='69a5f3e261459940688a4c14fdbdcd1d12a617d276076036161881dc937df25d'
OLD_NOTES=K['NOTES'][:-20]+bytes.fromhex('53353d0e690057fc8e7e73abe7aa2061fc2de839')
sha=K['sha']


def put(p,data):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_bytes(data if isinstance(data,bytes) else data.encode())
    p.chmod(0o700)


def test(d,raw,old,fit,rec,package):
    before=old/'prepared'
    after=package/'prepared'
    orig=before/('kit-'+OLD[:16]+'.tar.gz')
    full=after/('kit-'+NEW[:16]+'.tar.gz')
    assert sha(orig)==OLD_KIT
    assert sha(raw)==K['FIT']['PAIR']['android']
    _,control,_=K['FIT']['parts'](raw.read_bytes())
    assert control.count(OLD_NOTES)==1
    del control
    K['check_boot'](fit/'pair/boot.img')
    report=json.loads((package/'pair.json').read_bytes())
    assert report['launcher']==NEW and report['verified_probe'] and report['archive']==sha(full)
    image=rec/'image'
    image_hash,ram=PAIR['check_image'](image)
    assert image_hash==K['REC']
    with (image/'recovery.img').open('rb') as f, tempfile.TemporaryFile(dir=d) as out:
        n=struct.unpack_from('<I',f.read(4096),12)[0]
        sp.run(['lz4','-dc'],input=f.read(n),stdout=out,check=True)
        out.seek(0)
        for rel,content in PAIR['cpio_files'](out,ram).items():
            assert K['digest'](content)==ram[rel] and rel.split('/')[0] in ('system','twres')
            put(d/rel,content)
    data=d/'data'
    runtime=data/'adb/yudi-macos'
    runtime.mkdir(mode=0o700,parents=True)
    active=runtime/'active.conf'
    for n in ['carve_mb','reserve_mb','mapped_carve_size']:
        put(d/'sys/module/fki/parameters'/n,'0\n')
    put(d/'sys/module/firmware_class/parameters/path','\n')
    (d/'sys/kernel/tracing/instances').mkdir(parents=True)
    put(d/'proc/cmdline','androidboot.slot_suffix=_a\n')
    put(d/'proc/stat',''.join('cpu%d 1 2 3 4\n'%i for i in range(8)))
    put(d/'proc/meminfo','MemTotal:  16000000 kB\nMemFree: 13000000 kB\n')
    put(d/'proc/kallsyms','0000000000000000 T fki_file_sync\n')
    put(d/'proc/sys/kernel/random/boot_id','00000000-0000-0000-0000-000000000012\n')
    put(d/'mock/awk','#!/bin/sh\nexec /usr/bin/busybox awk "$@"\n')
    put(d/'mock/uname','#!/bin/sh\ntest "$1" = -r && echo 5.10.272\n')
    put(d/'mock/getprop','''#!/bin/sh
case "$1" in
    ro.product.device) echo yudi;;
    init.svc.recovery) echo running;;
    ro.boot.slot_suffix) echo _a;;
    twrp.user.0.decrypt) echo 1;;
    *) exit 44;;
esac
''')
    # Shell mock limits hooks to private boot-probe preflight. For the block
    # type check use a read-only file, never a raw device. No guest is started.
    put(d/'mock/sh',r'''#!/bin/sh
set -eu
case "$1" in
    */boot-probe.sh)
        case "$3" in --check-host|--check-memory) ;; *) exit 89;; esac
        sed 's/\[ -b "\$fit_boot" \]/[ -f "$fit_boot" ]/' "$1" >/tmp/probe
        exec /bin/sh -c '. /tmp/probe' "$@";;
esac
exec /bin/sh "$@"
''')
    (d/'delta').mkdir()
    def call(*cmd,live=False,written=False,refuse=None):
        put(d/'sys/kernel/notes',K['NOTES'] if live else OLD_NOTES)
        argv=['bwrap','--unshare-all','--die-with-parent','--uid','0','--gid','0',
              '--clearenv','--setenv','PATH','/mock:/usr/bin:/bin',
              '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib',
              '--symlink','usr/lib64','/lib64','--dev','/dev','--dir','/tmp','--bind',data,'/data',
              '--ro-bind',before,'/old','--ro-bind',after,'/new',
              '--ro-bind',fit/'pair/boot.img' if written else raw,'/dev/block/by-name/boot_a']
        for folder in ['system','twres','sys','proc','mock','delta']:
            argv+=['--bind' if folder=='sys' else '--ro-bind',d/folder,'/'+folder]
        for node in ['dri/card0','input/event0','kgsl-3d0','dma_heap/system','kmsg']:
            argv+=['--symlink','/dev/null','/dev/'+node]
        p=sp.run([*argv,'--','/bin/sh',*cmd],text=True,capture_output=True,timeout=150)
        if (p.returncode!=0)!=(refuse is not None) or (refuse and refuse not in p.stderr):
            raise ValueError((cmd[0],cmd[1],p.returncode,p.stderr[-280:],p.stdout[-150:]))
        return p.stdout

    call('/old/recovery.sh','stage')
    previous=runtime/'releases'/('kit-'+OLD[:16])
    disk=(previous/'WORK-DISK').read_text().strip()
    assert re.fullmatch('/data/local/tmp/yudi-kit-[0-9a-f]{20}/work.img',disk)
    put(d/disk[1:],b'cold disk fixture')
    inode,=re.findall(r'= "1 (\d+ 50000000000)"',(previous/'boot-probe.sh').read_text())
    put(d/'mock/stat','''#!/bin/sh
if [ "$2" = '%h %i %s' ] && [ "$3" = "'''+disk+'''" ]; then echo "1 '''+inode+'''"; exit 0; fi
exec /usr/bin/stat "$@"
''')
    call('/old/recovery.sh','select')
    original=active.read_bytes()
    assert original==(before/'candidate.conf').read_bytes()
    plan={n:h for h,n in (row.split('  ',1) for row in (previous/'sha256.installed').read_text().splitlines())}
    patch=d/'delta'/full.name
    count=delta(full,patch,plan)
    assert count==77
    call('/new/stage-kit.sh','/delta',NEW,sha(patch),OLD)
    release=runtime/'releases'/('kit-'+NEW[:16])
    assert sha(release/'boot-probe.sh')==report['verified_probe']
    print('staged',count,'reused',patch.stat().st_size,'delta bytes',flush=True)
    key='/data/adb/yudi-macos/releases/'+release.name
    choose=('/new/recovery.sh','select')
    for live,written,why in [(False,False,'running-kernel'),(False,True,'running-kernel'),(True,False,'slot-boot')]:
        call(*choose,live=live,written=written,refuse='FIT1 mismatched '+why)
        assert active.read_bytes()==original and not list(runtime.glob('selection-'+release.name))
    print('active.conf unchanged on old boot, pending reboot and wrong slot image',flush=True)
    call(*choose,live=True,written=True)
    assert active.read_bytes()==(after/'candidate.conf').read_bytes()
    check=('/system/bin/yudi-recovery.sh','check')
    r=call(*check,live=True,written=True)
    assert 'YUDI_RECOVERY_CHECKED' in r and 'YUDI_FIT_PAIR_OK slot=_a' in r
    print('paired selection and REC preflight accepted',flush=True)
    call(*check,live=False,written=True,refuse='FIT1 mismatched running-kernel')
    call(key+'/start.sh','synthetic','recovery',live=True,refuse='FIT1 mismatched slot-boot')
    assert not (d/(disk[1:]+'.yudi')).exists()
    assert not list(runtime.glob('.selection-*'))
    # The operator may already have restored the control Boot. Restore must
    # check the destination, without demanding the rejected kernel again.
    call('/system/bin/yudi-select.sh','restore-reviewed',NEW,OLD)
    assert active.read_bytes()==original
    assert 'YUDI_RECOVERY_CHECKED' in call(*check)
    print('wrong live pair refused before state writes, old selection and recovery restored',flush=True)


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('android','control','fit','rec','package'):
        p.add_argument(name,type=Path)
    args=p.parse_args()
    root=args.package.resolve(strict=True)
    assert root.is_relative_to(ROOT/'out')
    with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
        test(Path(tmp),*(v.resolve(strict=True) for v in vars(args).values()))
