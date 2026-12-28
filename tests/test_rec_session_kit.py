#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline upgrade and restoration exercise. Uses only regular files in a private namespace."""
from pathlib import Path
import json
import re
import runpy
import struct
import subprocess as sp
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
FIT=runpy.run_path(str(HERE/'test_rec_fit_live.py'))
put=FIT['put']
P=runpy.run_path(str(ROOT/'tools/boot-menu/session/project.py'))
OLD=P['TESTED']
TARGET=P['DST']/'candidate'
M=TARGET/'installer'/P['MENU']
OLD_IMAGE=P['NEW']/'image'
IMAGE=TARGET/'image'
CTL='/system/bin/yudi-recovery.sh'
BOOT=P['B']['BOOT']
OLD_ID=P['SAFE']['CURRENT']


def system(path,menu,dest):
    api=runpy.run_path(str(menu/'input-pair.py'))
    checksum, entries=api['check_image'](path)
    with (path/'recovery.img').open('rb') as f, tempfile.TemporaryFile(dir=dest.parent) as tmp:
        length=struct.unpack_from('<I',f.read(4096),12)[0]
        sp.run(['lz4','-dc'],input=f.read(length),stdout=tmp,check=True)
        tmp.seek(0)
        data=api['cpio_files'](tmp,entries)
    assert set(data)==set(entries)
    for rel,content in data.items():
        assert rel.startswith(('system/','twres/')) and '..' not in Path(rel).parts
        put(dest/rel,content)
        assert P['sha'](dest/rel)==entries[rel]
    return checksum,entries


def simulate(d, target=TARGET, history=None, *, previous_pair=None):
    old, old_image, old_id, expected = OLD, OLD_IMAGE, OLD_ID, P['B']['REC']
    if previous_pair:
        old, old_id, expected = previous_pair
        old_image = old/'image'
        assert (old/'prepared/candidate.conf').read_bytes()==(
            ('revision=kit-'+old_id[:16]+'\nlauncher_sha256='+old_id+'\n').encode())

    menu = target/'installer'/P['MENU']
    image = target/'image'
    report=json.loads((target/'build.json').read_bytes())
    new=report['launcher']
    assert new not in (old_id,P['SAFE']['FAILED']) and report['deployed'] is False
    P['B']['FIT']['check_boot'](BOOT)
    assert system(old_image,old/'installer'/P['MENU'],d/'previous')[0]==expected
    live,ram=system(image,menu,d/'current')
    assert live==report['recovery'] and report['selector']==ram[P['SEL']]
    assert P['sha'](target/'prepared/select-kit.sh')==report['selector']
    assert P['sha'](target/'prepared'/report['matched']['archive'])==report['archive']
    assert runpy.run_path(str(menu/'rec-local.py'))['check_pair'](image,target/'prepared')==report['matched']
    data=d/'data'
    runtime=data/'adb/yudi-macos'
    runtime.mkdir(mode=0o700,parents=True)
    active=runtime/'active.conf'
    for n in ['carve_mb','reserve_mb','mapped_carve_size']:
        put(d/'sys/module/fki/parameters'/n,'0\n')
    put(d/'sys/kernel/notes',FIT['K']['NOTES'])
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
    put(d/'mock/fsync','''#!/usr/bin/python3
import os,sys
fd=os.open(sys.argv[1],os.O_RDONLY)
os.fsync(fd)
os.close(fd)
''')
    put(d/'mock/sh',r'''#!/bin/sh
set -eu
case "$1" in
    */start.sh) test "$2" = --check || exit 87;;
    */boot-probe.sh)
        case "$3" in --check-host|--check-memory) ;; *) exit 89;; esac
        sed 's/\[ -b "\$fit_boot" \]/[ -f "$fit_boot" ]/' "$1" >/tmp/probe
        exec /bin/sh -c '. /tmp/probe' "$@";;
esac
exec /bin/sh "$@"
''')
    def call(*cmd,prior=False,refuse=False):
        layer=d/('previous' if prior else 'current')
        argv=['bwrap','--unshare-all','--die-with-parent','--uid','0','--gid','0',
              '--clearenv','--setenv','PATH','/mock:/usr/bin:/bin',
              '--ro-bind','/usr','/usr','--symlink','usr/bin','/bin','--symlink','usr/lib','/lib',
              '--symlink','usr/lib64','/lib64','--dev','/dev','--dir','/tmp','--bind',data,'/data',
              '--ro-bind',old/'prepared','/old','--ro-bind',target/'prepared','/new',
              '--ro-bind',BOOT,'/dev/block/by-name/boot_a']
        if history:
            argv+=['--ro-bind',image/'recovery.img','/dev/block/by-name/recovery_a']
        for folder in ['system','twres','sys','proc','mock']:
            root=layer if folder in ('system','twres') else d
            argv+=['--bind' if folder=='sys' else '--ro-bind',root/folder,'/'+folder]
        for node in ['dri/card0','input/event0','kgsl-3d0','dma_heap/system','kmsg']:
            argv+=['--symlink','/dev/null','/dev/'+node]
        p=sp.run([*argv,'--','/bin/sh',*cmd],text=True,capture_output=True,timeout=120)
        if (p.returncode!=0)!=refuse:
            raise ValueError((cmd[:2],p.returncode,p.stderr[-220:],p.stdout[-180:]))
        return p.stdout+p.stderr
    if history:
        put(d/'mock/protect',history['script'])
    call('/old/recovery.sh','stage',prior=True)
    previous=runtime/'releases'/('kit-'+old_id[:16])
    disk=(previous/'WORK-DISK').read_text().strip()
    assert re.fullmatch('/data/local/tmp/yudi-kit-[0-9a-f]{20}/work.img',disk)
    put(d/disk[1:],b'cold disk fixture')
    inode,=re.findall(r'= "1 (\d+ 50000000000)"',(previous/'boot-probe.sh').read_text())
    put(d/'mock/stat','''#!/bin/sh
if [ "$2" = '%h %i %s' ] && [ "$3" = "'''+disk+'''" ]; then echo "1 '''+inode+'''"; exit 0; fi
exec /usr/bin/stat "$@"
''')
    call('/old/recovery.sh','select',prior=True)
    original=active.read_bytes()
    assert original==(old/'prepared/candidate.conf').read_bytes()
    print('original selection',old_id[:16],flush=True)
    assert 'YUDI_REC_TRANSFER_OK' in call('/new/recovery.sh','check')
    call('/new/recovery.sh','stage')
    if history:
        history['exercise'](d, call, runtime, target)
        assert active.read_bytes()==original
        assert (d/disk[1:]).read_bytes()==b'cold disk fixture' and not (d/(disk[1:]+'.yudi')).exists()
        return
    switch=('/new/recovery.sh','select')
    call(*switch,prior=True,refuse=True)
    assert active.read_bytes()==original
    print('upgrading on mismatched recovery refused',flush=True)
    call(*switch)
    assert active.read_bytes()==(target/'prepared/candidate.conf').read_bytes()
    assert 'YUDI_RECOVERY_CHECKED' in call(CTL,'check')
    call(CTL,'switch-check')
    print('new selection and ordered Wi-Fi preflight',new[:16],flush=True)
    restore=('/system/bin/yudi-select.sh','restore-reviewed',new,old_id)
    call(*restore,refuse=True)
    assert active.read_bytes()==(target/'prepared/candidate.conf').read_bytes()
    call(*restore,prior=True)
    assert active.read_bytes()==original
    assert 'YUDI_RECOVERY_CHECKED' in call(CTL,'check',prior=True)
    assert not (runtime/'.recovery-result').exists()
    assert (d/disk[1:]).read_bytes()==b'cold disk fixture' and not (d/(disk[1:]+'.yudi')).exists()
    print('crossed restore refused, original REC and kit restored, no disk writes')


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    with tempfile.TemporaryDirectory(dir=P['DST']) as trial:
        simulate(Path(trial))
