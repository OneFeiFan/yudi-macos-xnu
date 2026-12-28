#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Optional local-only recovery simulation using the locked 1b57 REC archive.
No device, user disk, network or release launcher from the faulty kit is used.
"""
from pathlib import Path
import re
import runpy
import struct
import subprocess as sp
import tarfile
import tempfile

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'out'
HERE=OUT/'rec-restore-safety-1228'
GUARD=runpy.run_path(str(ROOT/'tools/boot-menu/restore-safety/stage.py'))
BASE=runpy.run_path(str(ROOT/'tests/test_rec_fit_live.py'))
put, sha=BASE['put'],BASE['sha']
PAIR=BASE['PAIR']
A,B,C=GUARD['OLD'],GUARD['FAILED'],GUARD['CURRENT']
BASE_KITS=[
    (A,'rec-fki-timing-1228/paired',BASE['OLD_KIT']),
    (B,'rec-complete-1228/final','4043a282bd9c39c96f31c6711a6d011605c92955fb6727902e63f86398b37e18'),
    (C,'rec-complete-1228/family','2d2acf1a8b6af1d9c829c63242f5e90ddb7a1cb8a0af207eda6177dcc87033f5')]
RAW=OUT/'dual-boot/device-20261212/android.img'
IMAGE=OUT/'rec-airfix-1228/native/image'
REC=IMAGE/'recovery.img'


def conf(s):
    return 'revision=kit-'+s[:16]+'\nlauncher_sha256='+s+'\n'


def trial(d):
    image_hash,ram=PAIR['check_image'](IMAGE)
    assert image_hash==BASE['K']['REC'] and sha(RAW)==BASE['K']['FIT']['PAIR']['android']
    assert RAW.read_bytes().count(BASE['OLD_NOTES'])==1
    with REC.open('rb') as f, tempfile.TemporaryFile(dir=d) as out:
        n=struct.unpack_from('<I',f.read(4096),12)[0]
        sp.run(['lz4','-dc'],input=f.read(n),stdout=out,check=True)
        out.seek(0)
        for rel,content in PAIR['cpio_files'](out,ram).items():
            assert BASE['K']['digest'](content)==ram[rel] and rel.split('/')[0] in ('system','twres')
            put(d/rel,content)
    data=d/'data'
    r=data/'adb/yudi-macos'
    # Build the exact two historical edges. Only read the intermediate
    # launcher as data; never run that archive (including --check).
    for s,folder,digest in BASE_KITS:
        arc=OUT/folder/'prepared'/('kit-'+s[:16]+'.tar.gz')
        assert sha(arc)==digest
        rel=r/'releases'/('kit-'+s[:16])
        rel.mkdir(mode=0o700,parents=True)
        with tarfile.open(arc,'r|gz') as tar:
            for m in tar:
                if m.isdir():
                    continue
                key=m.name.removeprefix('./')
                assert m.isfile() and not key.startswith('/') and '..' not in Path(key).parts
                if s==B and key!='start.sh':
                    continue
                with tar.extractfile(m) as f:
                    put(rel/key,f.read())
        assert sha(rel/'start.sh')==s
    r.chmod(0o700)
    def config(path,content):
        put(path,conf(content))
        path.chmod(0o600)
    active=r/'active.conf'
    config(active,C)
    records=[]
    for now,then in ((C,B),(B,A)):
        slot=r/('selection-kit-'+now[:16])
        slot.mkdir(mode=0o700)
        path=slot/'before.conf'
        config(path,then)
        records.append((path,then,path.stat().st_ino))
    for n in ['carve_mb','reserve_mb','mapped_carve_size']:
        put(d/'sys/module/fki/parameters'/n,'0\n')
    put(d/'sys/module/firmware_class/parameters/path','\n')
    (d/'sys/kernel/tracing/instances').mkdir(parents=True)
    put(d/'proc/cmdline','androidboot.slot_suffix=_a\n')
    put(d/'proc/stat',''.join('cpu%d 1 2 3 4\n'%i for i in range(8)))
    put(d/'proc/meminfo','MemTotal:  16000000 kB\nMemFree: 13000000 kB\n')
    put(d/'proc/kallsyms','0000000000000000 T fki_file_sync\n')
    put(d/'proc/sys/kernel/random/boot_id','00000000-0000-0000-0000-000000000012\n')
    put(d/'mock/fsync','''#!/usr/bin/python3
import os, sys
fd=os.open(sys.argv[1],os.O_RDONLY)
os.fsync(fd)
os.close(fd)
''')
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
    old=r/'releases'/('kit-'+A[:16])
    disk=(old/'WORK-DISK').read_text().strip()
    assert re.fullmatch('/data/local/tmp/yudi-kit-[0-9a-f]{20}/work.img',disk)
    put(d/disk[1:],b'cold disk fixture')
    inode,=re.findall(r'= "1 (\d+ 50000000000)"',(old/'boot-probe.sh').read_text())
    put(d/'mock/stat','''#!/bin/sh
if [ "$2" = '%h %i %s' ] && [ "$3" = "'''+disk+'''" ]; then echo "1 '''+inode+'''"; exit 0; fi
exec /usr/bin/stat "$@"
''')
    put(d/'mock/sh','''#!/bin/sh
set -eu
case "$1" in
    */kit-'''+B[:16]+'''/*) echo bad-execution > /data/unexpected; exit 42;;
    */start.sh) test "$2" = --check || exit 43;;
    */boot-probe.sh) test "$3" = --check-host || exit 44;;
esac
exec /bin/sh "$@"
''')
    script=GUARD['selector']((ROOT/'tools/installer/select-kit.sh').read_text())
    assert script.count('test -b /dev/block/')==2
    put(d/'mock/choose',script.replace('test -b /dev/block/','test -f /dev/block/'))

    def call(*cmd,wrong=False,fail=False):
        put(d/'sys/kernel/notes',BASE['K']['NOTES'] if wrong else BASE['OLD_NOTES'])
        argv=['bwrap','--unshare-all','--die-with-parent','--uid','0','--gid','0',
              '--clearenv','--setenv','PATH','/mock:/usr/bin:/bin',
              '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib',
              '--symlink','usr/lib64','/lib64','--dev','/dev','--dir','/tmp','--bind',data,'/data',
              '--ro-bind',RAW,'/dev/block/by-name/boot_a','--ro-bind',REC,'/dev/block/by-name/recovery_a']
        for folder in ['system','twres','sys','proc','mock']:
            argv+=['--bind' if folder=='sys' else '--ro-bind',d/folder,'/'+folder]
        for node in ['dri/card0','input/event0','kgsl-3d0','dma_heap/system','kmsg']:
            argv+=['--symlink','/dev/null','/dev/'+node]
        p=sp.run([*argv,'--','/bin/sh',*cmd],text=True,capture_output=True,timeout=90)
        if bool(p.returncode)!=fail:
            raise ValueError((cmd[1],p.returncode,p.stderr[-210:],p.stdout[-130:]))
        assert not (data/'unexpected').exists()
        if fail:
            assert active.read_text()==conf(C)
        return p.stdout

    args=('/mock/choose','restore-past-failed',C,B,A)
    call('/mock/choose','restore-reviewed',C,B,fail=True)
    call(*args,wrong=True,fail=True)
    print('blocked reviewed target and wrong running kernel; history retained',flush=True)
    assert 'YUDI_SELECTION_OK rescue' in call(*args)
    assert active.read_text()==conf(A)
    assert 'YUDI_RECOVERY_CHECKED' in call('/system/bin/yudi-recovery.sh','check')
    assert all(p.stat().st_ino==ino and p.read_text()==conf(then) for p,then,ino in records)
    assert not (d/(disk[1:]+'.yudi')).exists()
    print('4a478ef8 + 917d5ad6: b547db48 -> 1b570cd7; 710b9aac not executed; old REC preflight OK')


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    HERE.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=HERE) as scratch:
        trial(Path(scratch))
