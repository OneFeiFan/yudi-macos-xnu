#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Only isolated Linux namespaces and private releases. No ADB, guest or block writes."""
import fcntl
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tarfile
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
KIT = runpy.run_path(str(HERE/'test_rec_session_kit.py'))
MENU = ROOT/'tools/boot-menu'
OUT = ROOT/'out/rec-joint-day-1228'
TARGET = OUT/'session'
BAD = '51197fc408d73af2b37c697a8659d15b0ad241a31d8b1f1dd82cc551aa57c331'
NOW = 'e7f4e3b6711cd2d848df9d78533dce99bec02ad1f13fd393a8f09306c408472e'
OLD = KIT['OLD_ID']
put = KIT['put']


def exercise(d, call, runtime, target):
    act = runtime/'active.conf'
    def review():
        return sp.check_output([d/'reader',runtime],text=True).strip()
    def active():
        assert act.read_bytes()==(target/'prepared/candidate.conf').read_bytes()
    # Use the authentic, relinked history parser, prior to adding new rejection IDs.
    code = runpy.run_path(str(MENU/'session/relink.py'))['header']((MENU/'yudi-once.hpp').read_text())
    put(d/'yudi-once.hpp',code)
    sp.run(['c++','-Wall','-Wextra','-Werror','-std=c++14','-I',d,'-x','c++','-','-o',d/'reader'],
           text=True,check=True,input="""
#include "yudi-once.hpp"
#include <cstdio>
int main(int argc,char**argv) {
    if(argc!=2) return 2;
    const auto p=yudi::review(argv[1]);
    if(p.valid()) puts(p.previous.c_str());
}
""")
    call('/new/recovery.sh','select')
    active()
    # Recreate the two exact receipts. Only the rejected script is inspected as data.
    slot=runtime/('selection-kit-'+NOW[:16])
    parent=runtime/('selection-kit-'+BAD[:16])
    held=runtime/('.held-kit-'+NOW[:16]+'-kit-'+BAD[:16])
    bad=runtime/('releases/kit-'+BAD[:16])
    bad.mkdir(mode=0o700)
    archive=OUT/'reclaim/prepared'/('kit-'+BAD[:16]+'.tar.gz')
    with tarfile.open(archive) as f:
        put(bad/'start.sh',f.extractfile('./start.sh').read())
    mock=d/'mock/sh'
    mock.write_text(mock.read_text().replace('case "$1" in',
        'case "$1" in\n    *kit-'+BAD[:16]+'*/start.sh) touch /data/BAD; exit 80;;'))
    parent.mkdir(mode=0o700)
    shutil.copy2(slot/'before.conf',parent/'before.conf')
    (slot/'before.conf').write_bytes((OUT/'reclaim/prepared/candidate.conf').read_bytes())
    original=(slot/'before.conf').stat().st_ino
    assert review()==BAD
    print('actual pre-fix review exposed rejected entry',flush=True)
    def run(action,refuse=False):
        result=call('/mock/protect',action,refuse=refuse)
        active()
        assert not (d/'data/BAD').exists()
        return result
    assert 'state=exposed' in run('check')
    run('prepare-b547',True)
    for marker in (runtime/'.fox-next',runtime/'.upgrade-pending',d/'sys/module/xnu'):
        marker.mkdir()
        run('isolate',True)
        marker.rmdir()
    with (runtime/'.select.lock').open() as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        run('isolate',True)
    changed=(slot/'before.conf').read_bytes()
    (slot/'before.conf').write_bytes(changed[:-2]+b'0\n')
    run('isolate',True)
    (slot/'before.conf').write_bytes(changed)
    assert review()==BAD
    assert 'ISOLATED' in run('isolate')
    assert review()=='' and not slot.exists() and (held/'before.conf').stat().st_ino==original
    assert 'state=isolated' in run('isolate')
    rollback=('/system/bin/yudi-select.sh','restore-reviewed',NOW,BAD)
    call(*rollback,refuse=True)
    run('prepare-b547',True)
    assert not slot.exists()
    print('locked, pending, active guest, altered and stale review refused; bad edge hidden',flush=True)
    # Only stopped Android can reconstruct the good one-step selection.
    prop=d/'mock/getprop'
    saved=prop.read_text()
    prop.write_text(saved.replace('init.svc.recovery) echo running;;',
                    'init.svc.recovery) echo stopped;;\n    sys.boot_completed) echo 1;;'))
    run('prepare-b547',True)
    backup=d/'data/local/tmp/.yudi-joint-ca5ff38e/rollback/recovery.img'
    backup.parent.mkdir(mode=0o700,parents=True)
    shutil.copyfile(KIT['OLD_IMAGE']/'recovery.img',backup)
    assert 'READY_B547' in run('prepare-b547')
    assert 'state=prepared' in run('prepare-b547')
    assert review()==OLD
    assert (held/'before.conf').read_bytes()==changed
    assert (parent/'before.conf').read_bytes()==(slot/'before.conf').read_bytes()
    assert (parent/'before.conf').stat().st_ino!=(slot/'before.conf').stat().st_ino
    call(*rollback,refuse=True)
    active()
    module=d/'data/adb/modules/yudi.macos.launcher/launch.sh'
    put(module,(ROOT/'magisk/launch.sh').read_bytes())
    result=call('/new/select-kit.sh','restore',NOW)
    assert 'YUDI_SELECTION_OK restore' in result
    prop.write_text(saved)
    assert act.read_bytes()==(KIT['OLD']/'prepared/candidate.conf').read_bytes()
    assert 'YUDI_RECOVERY_CHECKED' in call(KIT['CTL'],'check',prior=True)
    assert not (d/'data/BAD').exists() and (held/'before.conf').stat().st_ino==original
    print('only b547 published; previous REC validated; rejected script never executed',flush=True)


if __name__=='__main__':
    if not __debug__:
        raise SystemExit('assertions required')
    # Substitute read-only image files for the two block devices.
    script=(MENU/'joint-day/rescue/protect.sh').read_text().replace(
        '[ -b "/dev/block/by-name/$part" ]','[ -f "/dev/block/by-name/$part" ]')
    with TemporaryDirectory(dir=OUT/'tmp') as work:
        KIT['simulate'](Path(work),TARGET,dict(script=script,exercise=exercise))
    print('work disk fixture unchanged')
