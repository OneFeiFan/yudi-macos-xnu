#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replay a cold-copy REC selection using only tiny, generated local fixtures."""
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools/boot-menu/storage/resize'))
import pair
fixture = runpy.run_path(str(ROOT/'tests/test_rec_resize.py'))


def large_metadata():
    # Synthetic NXSB test records only. This does NOT implement APFS growth.
    buf = fixture['blank_copy'](gpt_only=True)
    first = fixture['START'][1]*512
    for pos in (first, first+4096):
        block = memoryview(buf)[pos:pos+4096]
        struct.pack_into('<Q', block, 40, 21+256)
        fixture['checksum'](block)
    return buf


def conf(digest):
    return f'revision=kit-{digest[:16]}\nlauncher_sha256={digest}\n'


def fake_release(tmp, runtime, tag, data):
    disk = '/data/local/tmp/yudi-kit-'+tag*20+'/work.img'
    local = tmp/disk[1:]
    local.parent.mkdir(parents=True,mode=0o700)
    local.write_bytes(data)
    local.chmod(0o600)
    store = Path(str(local)+'.yudi')
    store.mkdir(mode=0o700)
    key = store/'keystore.bin'
    key.write_bytes(bytes(1 << 20))
    key.chmod(0o600)
    folder = tmp/tag
    folder.mkdir(mode=0o700)
    probe = f'''disk={disk}
test "$(stat -c '%h %i %s' "$disk")" = "1 {local.stat().st_ino} {len(data)}" || fail 'disk'
root_uuid={UUID(int=1)} boot_uuid={UUID(int=10)} preboot_uuid={UUID(int=10)}
'''
    files = {'WORK-DISK':disk+'\n', 'boot-probe.sh':probe, 'GRAPHICS':'b13\n',
             'MACOS-BUILD':'26B123\n','REC-INPUT.json':'mock','REC-INPUT.sha256':'mock',
             'guest/yudi-payload.img':'payload', 'firmware/trustcache.bin':'same'}
    sums = ''
    for name, value in files.items():
        obj = folder/name
        obj.parent.mkdir(exist_ok=True)
        obj.write_text(value)
        sums += pair.sha(value.encode())+'  '+name+'\n'
    (folder/'sha256.installed').write_text(sums)
    start = f'''#!/bin/sh
set -eu
cd "$(dirname "$0")"
test "$1" = --check
test "$(sha256sum sha256.installed | cut -d ' ' -f1)" = {pair.sha(sums.encode())}
sha256sum -c sha256.installed >/dev/null
if [ "${{2:-}}" = recovery ]; then echo YUDI_RECOVERY_READY=1; fi
echo YUDI_RELEASE_VERIFIED
exit 0
export YUDI_STATE_DIR={disk}.yudi
export YUDI_WORK_DISK={disk} YUDI_CONSUMER=fixture
'''
    (folder/'start.sh').write_text(start)
    (folder/'start.sh').chmod(0o700)
    ident = pair.sha(start.encode())
    target = runtime/'releases'/('kit-'+ident[:16])
    folder.rename(target)
    folder.mkdir()
    (folder/'candidate.conf').write_text(conf(ident))
    archive = folder/(target.name+'.tar.gz')
    with tarfile.open(archive, 'x:gz') as tar:
        tar.add(target, arcname='.')
    (folder/'recovery.sh').write_text('verify '+archive.name+' '+pair.sha(archive.read_bytes())+'\n')
    return local, key, pair.release(folder)


class Kit(unittest.TestCase):
    def test_no_implicit_swap_or_unverified_checker(self):
        self.assertIs(pair.checker(), pair.LOCAL['check_pair'])
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)
            (source/'SHA256SUMS').write_bytes(b'wrong kit')
            with self.assertRaisesRegex(ValueError, 'unexpected offline REC installer'):
                pair.checker(source)


class Switch(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = tmp = Path(temp.name)
        self.runtime = runtime = tmp/'runtime'
        runtime.mkdir(mode=0o700)
        (runtime/'releases').mkdir(mode=0o700)
        self.old, self.old_key, a = fake_release(tmp,runtime,'a',fixture['synthetic']())
        self.new, self.new_key, b = fake_release(tmp,runtime,'b',large_metadata())
        self.a, self.b = pair.bind_cold(a,self.old),pair.bind_cold(b,self.new)
        self.orig, self.next = a['launcher'], b['launcher']
        self.selector = pair.script(self.a,self.b)
        self.active = runtime/'active.conf'
        self.active.write_text(conf(self.orig))
        self.active.chmod(0o600)
        self.slot = runtime/('selection-kit-'+self.next[:16])

    def choose(self, what='select-resized', *, ok=True, ordinary=False, current=None):
        prefix = '''getprop() {
    case "$1" in
        init.svc.recovery) echo running ;;
        twrp.user.0.decrypt) echo 1 ;;
        ro.product.device) echo yudi ;;
        *) return 1 ;;
    esac
}
'''
        program = pair.SELECT.read_text() if ordinary else self.selector
        opts = ['select',self.next] if ordinary else [what,self.next,current or self.orig]
        user = str(os.getuid())+':'+str(os.getgid())
        for old,new in (('/data/adb/yudi-macos',self.runtime),
                        ('/system/bin/yudi-launch.sh',ROOT/'magisk/launch.sh'),
                        ('/sys/module/',str(self.tmp)+'/modules/'),
                        ('/tmp/yudi-recovery-live',self.tmp/'live'),
                        ('"$(id -u)" = 0','1 = 1'),('0:0:700',user+':700'),
                        ('0:0:600:1',user+':600:1'),('    volume=$1','    volume='+str(self.tmp)+'$1')):
            program = program.replace(old,str(new))
        before = self.active.read_bytes()
        result = subprocess.run(['sh','-s','--',*opts],input=prefix+program,cwd=self.tmp,
                                text=True,capture_output=True,timeout=8)
        self.assertEqual(result.returncode==0,ok,result.stdout+result.stderr)
        if not ok:
            self.assertEqual(before,self.active.read_bytes())
        self.assertFalse(list(self.runtime.glob('.selection-*')))
        return result

    def test_stock_rejects_and_explicit_can_restore_failed_candidate(self):
        result = self.choose(ok=False,ordinary=True)
        self.assertIn('YUDI_REC_SELECTION_CONFLICT WORK-DISK', result.stderr)
        original = self.old.read_bytes()
        self.choose()
        self.assertEqual(self.active.read_text(),conf(self.next))
        self.assertEqual((self.slot/'before.conf').read_text(),conf(self.orig))
        self.new.write_bytes(b'failed copy')
        self.new_key.unlink()
        self.choose('restore-original')
        self.assertEqual(self.active.read_text(),conf(self.orig))
        self.assertFalse(self.slot.exists())
        self.assertEqual(self.old.read_bytes(),original)
        self.assertEqual(self.new.read_bytes(),b'failed copy')

    def test_refuse_stale_key_and_new_disk(self):
        self.new_key.write_bytes(b'x'*(1<<20))
        self.choose(ok=False)
        self.new_key.write_bytes(bytes(1<<20))
        with self.new.open('r+b') as f:
            f.seek(128)
            f.write(b'X')
        self.choose(ok=False)
        self.assertFalse(self.slot.exists())

    def test_refuse_stale_before_conf_and_allow_interrupted_restore(self):
        self.choose()
        before = self.slot/'before.conf'
        before.write_text(conf('f'*64))
        self.choose('restore-original',ok=False)
        before.write_text(conf(self.orig))
        self.active.write_text(conf(self.orig))  # interrupted after publication
        self.choose('restore-original')
        self.assertFalse(self.slot.exists())
        self.assertEqual(self.active.read_text(),conf(self.orig))

    def test_stopped_and_pinned_only(self):
        self.choose(ok=False,current='b'*64)
        for node in (self.tmp/'live',self.tmp/'modules/xnu',self.runtime/'.fox-next',
                     self.runtime/'.upgrade-pending'):
            node.parent.mkdir(exist_ok=True)
            node.mkdir()
            self.choose(ok=False)
            node.rmdir()
        self.new_key.unlink()
        self.new_key.symlink_to(self.old_key)
        self.choose(ok=False)
        self.assertFalse(self.slot.exists())

    def test_refuse_stale_rollback_destination(self):
        self.choose()
        with self.old.open('r+b') as f:
            f.seek(240)
            f.write(b'X')
        self.choose('restore-original',ok=False)
        self.assertEqual(self.active.read_text(),conf(self.next))
        self.assertTrue(self.slot.exists())

    def test_recovery_marker_changed_without_geometry_change(self):
        with self.new.open('r+b') as f:
            f.seek(self.b['parts']['recovery']['last']*512)
            f.write(b'changed')
        new = pair.bind_cold(self.b, self.new)
        with self.assertRaisesRegex(ValueError, 'identities'):
            pair.script(self.a,new)

    def test_original_selector_refuses_and_does_not_remove_other_state(self):
        self.choose()
        self.choose('restore-original',ok=False,current='c'*64)
        self.assertTrue(self.slot.exists())
        self.assertEqual(self.active.read_text(),conf(self.next))

    def test_reject_wrong_kit_or_partial_expansion(self):
        for bad in (dict(self.b,normalized=()),dict(self.b,stable=()),
                    dict(self.b,inode=self.a['inode']),dict(self.b,disk=self.a['disk'])):
            with self.assertRaises(ValueError):
                pair.script(self.a,bad)
        self.new.write_bytes(fixture['blank_copy'](gpt_only=True))
        with self.assertRaisesRegex(ValueError,'incomplete'):
            pair.bind_cold(self.b,self.new)


if __name__ == '__main__':
    unittest.main()
