#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the generated A-slot helper against ordinary files only. Private fixtures."""
from pathlib import Path
import os
import runpy
import shutil
import subprocess as sp
import sys
import tarfile
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
FIX = runpy.run_path(str(ROOT/'tests/test_rec_joint_home_live.py'))
API = runpy.run_path(str(ROOT/'tools/boot-menu/joint-day/home/transition.py'))
old, new = API['NOW'], API['NEXT']
put = FIX['KIT']['put']
sha = FIX['KIT']['P']['sha']


def staged(root, pair, launcher):
    archive, = (pair/'prepared').glob('kit-*.tar.gz')
    assert sha(archive)==API['RAM']['ARCHIVES'][launcher]
    release = root/'releases'/('kit-'+launcher[:16])
    release.mkdir(mode=0o700, parents=True)
    with tarfile.open(archive) as tg:
        for name in ('WORK-DISK','GRAPHICS','MACOS-BUILD','guest/yudi-payload.img',
                     'firmware/trustcache.bin','start.sh'):
            put(release/name,tg.extractfile('./'+name).read())
    assert sha(release/'start.sh')==launcher


def replay(tmp, target, *, isolated=None):
    assert API['script']()==(target/'service/recovery-a.sh').read_bytes()
    raw = API['script']().decode()
    assert raw.count('test -b ')==2
    put(tmp/'tools/maintain',raw.replace('test -b ','test -f '))
    put(tmp/'tools/blockdev','#!/bin/sh\nexec stat -Lc %s "$2"\n')
    put(tmp/'tools/getprop','''#!/bin/sh
case "$1" in
    ro.product.device) echo yudi;;
    ro.product.model) echo 2307BRPDCC;;
    ro.boot.slot_suffix) echo _a;;
    *) exit 44;;
esac
''')
    # The real preflight is run in test_rec_joint_home_live, with full kits.
    put(tmp/'tools/sh','#!/bin/sh\ncase "$1:$2" in */start.sh:--check) exit 0;; *) exit 18;; esac\n')
    put(tmp/'tools/sync','#!/bin/sh\nexit 0\n')
    put(tmp/'sys/kernel/notes',FIX['KIT']['FIT']['K']['NOTES'])
    power = tmp/'sys/class/power_supply/battery/capacity'
    put(power,'68\n')
    work = tmp/'data/local/tmp'/('.yudi-home-'+new[:8])
    work.mkdir(mode=0o700,parents=True)
    owner = tmp/'data/adb/yudi-macos'
    owner.mkdir(mode=0o700,parents=True)
    put(owner/'.select.lock','')
    before = FIX['OLD']
    for root, launch in ((before,old),(target,new)):
        staged(owner,root,launch)
    active = owner/'active.conf'
    shutil.copyfile(before/'prepared/candidate.conf',active)
    active.chmod(0o600)
    block = tmp/'recovery.img'
    backup = work/'rollback/recovery.img'
    shutil.copyfile(before/'image/recovery.img',block)
    shutil.copyfile(target/'image/recovery.img',work/'recovery.img')
    def run(action, refused=False):
        r = sp.run(['bwrap','--unshare-all','--die-with-parent','--uid','0','--gid','0',
            '--clearenv','--setenv','PATH','/tools:/usr/bin:/bin','--ro-bind','/usr','/usr',
            '--symlink','usr/bin','/bin','--symlink','usr/lib','/lib','--symlink','usr/lib64','/lib64',
            '--dev','/dev','--ro-bind',FIX['KIT']['BOOT'],'/dev/block/sde14',
            '--bind',block,'/dev/block/sde28','--symlink','../sde14','/dev/block/by-name/boot_a',
            '--symlink','../sde28','/dev/block/by-name/recovery_a',
            '--ro-bind',tmp/'tools','/tools','--ro-bind',tmp/'sys','/sys',
            '--bind',tmp/'data','/data','--','/bin/sh','/tools/maintain',action],
            timeout=60,capture_output=True,text=True)
        assert (r.returncode!=0)==refused,(action,r.stderr[-280:])
        return r.stderr+r.stdout
    prior = owner/('selection-kit-'+(isolated or old)[:16])
    prior.mkdir(mode=0o700)
    assert 'isolate previous' in run('backup',True)
    prior.rmdir()
    assert 'YUDI_REC_BACKUP_OK' in run('backup') and sha(backup)==API['OLD']
    install, restore = 'install-'+new[:8], 'restore-'+API['OLD'][:8]
    put(power,'21\n')
    assert 'device' in run(install,True) and sha(block)==API['OLD']
    put(power,'68\n')
    busy = owner/'.fox-next'
    put(busy,'1')
    assert 'busy' in run(install,True)
    busy.unlink()
    # Simulate a one-shot partial write. The same helper must put the backup
    # back, refuse to mark success and leave the active selection alone.
    put(tmp/'tools/dd','''#!/bin/sh
case "$1" in
    if=recovery.img) /usr/bin/dd "$@" count=1; exit 6;;
    *) exec /usr/bin/dd "$@";;
esac
''')
    assert 'previous recovery restored' in run(install,True)
    assert sha(block)==sha(backup)==API['OLD'] and sha(active)==API['BEFORE']
    (tmp/'tools/dd').unlink()
    assert 'YUDI_REC_WRITTEN' in run(install) and sha(block)==API['NEW']
    assert 'YUDI_REC_RESTORED' in run(restore) and sha(block)==API['OLD']
    assert sha(active)==API['BEFORE'] and sha(backup)==API['OLD']
    print('ordinary files only: history / battery / queued request refused; partial write rolled back')
    print('backup, installation, readback, restoration passed; active unchanged')


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    os.umask(0o077)
    scratch = FIX['OUT']/'tmp'
    scratch.mkdir(mode=0o700,parents=True,exist_ok=True)
    with TemporaryDirectory(dir=scratch) as tmp:
        replay(Path(tmp),Path(sys.argv[1]).resolve() if len(sys.argv)==2 else FIX['OUT']/'candidate')
