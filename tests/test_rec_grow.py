#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the opt-in copy and guest probe, using generated small fixtures."""
import errno
import json
from contextlib import redirect_stdout
from io import StringIO
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools/boot-menu/storage/resize'))
import grow
import maintenance
import pair

PREVIOUS = runpy.run_path(str(ROOT/'tests/test_rec_resize_pair.py'))
SAMPLE = PREVIOUS['fixture']['synthetic']
DATA = SAMPLE()  # existing unmounted 201 KiB fixture; no APFS changes here
GIB = grow.M*1024
SHA = hashlib.sha256(DATA).hexdigest()


class Temporary(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory(dir=grow.OUTPUT)
        self.addCleanup(t.cleanup)
        self.tmp = Path(t.name)
        self.source = self.tmp/'before.raw'
        self.source.write_bytes(DATA)
        self.source.chmod(0o400)
        self.new = self.tmp/'candidate.raw'

    def tearDown(self):
        self.assertFalse(list(self.tmp.glob('.grow-*')))
        self.assertEqual(DATA, self.source.read_bytes())


class Copy(Temporary):
    def test_real_file_pipeline(self):
        result = grow.prepare(self.source,self.new,SHA,1,0)
        self.assertEqual(result['phase'],'gpt_only')
        self.assertEqual(self.new.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.new.stat().st_nlink,1)
        raw = self.new.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), result['sha256'])
        self.assertEqual(raw,PREVIOUS['fixture']['blank_copy']())
        self.assertIn(b'No problems found', subprocess.run(
            ['sgdisk','--verify',self.new],check=True,capture_output=True,env=dict(os.environ,LC_ALL='C')).stdout)

    def test_existing_or_link_never_replaced(self):
        self.new.symlink_to(self.source)
        with self.assertRaises(ValueError):
            grow.prepare(self.source,self.new,SHA,1,0)
        self.assertTrue(self.new.is_symlink())
        self.new.unlink()
        self.new.write_bytes(b'keep')
        with self.assertRaises(ValueError):
            grow.prepare(self.source,self.new,SHA,1,0)
        self.assertEqual(self.new.read_bytes(),b'keep')

    def test_wrong_digest_does_not_publish(self):
        with self.assertRaisesRegex(ValueError,'digest'):
            grow.prepare(self.source,self.new,'c'*64,1,0)
        self.assertFalse(self.new.exists())

    def test_failed_preallocation_and_sync(self):
        for fail in ('posix_fallocate','fsync'):
            with self.subTest(fail=fail), patch.object(os, fail, side_effect=OSError(errno.ENOSPC,'injected')):
                with self.assertRaises(OSError):
                    grow.prepare(self.source,self.new,SHA,1,0)
                self.assertFalse(self.new.exists())

    def test_corrupt_readback(self):
        real = grow.verify_candidate
        def flip(path,*args):
            # Only the fresh zero gap, clear of all APFS bytes.
            with path.open('r+b') as target:
                target.seek(len(DATA))
                target.write(b'X')
            return real(path,*args)
        with patch.object(grow,'verify_candidate',flip), self.assertRaisesRegex(ValueError,'exact relocation'):
            grow.prepare(self.source,self.new,SHA,1,0)
        self.assertFalse(self.new.exists())

    def test_publication_collision(self):
        link = os.link
        def race(*args,**kwargs):
            self.new.write_bytes(b'must stay')
            return link(*args,**kwargs)
        with patch.object(os,'link',race), self.assertRaises(FileExistsError):
            grow.prepare(self.source,self.new,SHA,1,0)
        self.assertEqual(self.new.read_bytes(),b'must stay')

    def test_short_writes(self):
        real = os.write
        with patch.object(os,'write',lambda fd,b: real(fd,b[:2048])):
            grow.prepare(self.source,self.new,SHA,1,0)
        self.assertEqual(self.new.read_bytes(),PREVIOUS['fixture']['blank_copy']())


class Handoff(Temporary):
    choose = PREVIOUS['Switch'].choose

    def setUp(self):
        super().setUp()
        grow.prepare(self.source,self.new,SHA,1,0)
        self.runtime = self.tmp/'runtime'
        self.runtime.mkdir(mode=0o700)
        (self.runtime/'releases').mkdir(mode=0o700)
        fake = PREVIOUS['fake_release']
        self.prev, _, a = fake(self.tmp,self.runtime,'c',DATA)
        self.ready, _, b = fake(self.tmp,self.runtime,'d',self.new.read_bytes())
        self.bindings = a,b
        left,right,self.params = maintenance.compare(a,b,self.source,self.new)
        self.orig,self.next = left['launcher'],right['launcher']
        self.selector = maintenance.selector(left,right)
        self.active = self.runtime/'active.conf'
        self.active.write_text(PREVIOUS['conf'](self.orig))
        self.active.chmod(0o600)

    def test_explicit_mode_only(self):
        with self.assertRaisesRegex(ValueError,'incomplete'):
            pair.bind_cold(self.bindings[1],self.new)
        self.choose('select-resized',ok=False)
        self.choose('select-maintenance')
        self.assertEqual(self.active.read_text(),PREVIOUS['conf'](self.next))
        self.ready.unlink()
        self.choose('restore-original')
        self.assertEqual(self.active.read_text(),PREVIOUS['conf'](self.orig))

    def test_private_bound_plan_and_probe_no_host_paths(self):
        before, after, params = maintenance.compare(*self.bindings,self.source,self.new)
        data = maintenance.capacity_plan(before,after,params)
        self.assertEqual(data['candidate']['checksum'], hashlib.sha256(self.new.read_bytes()).hexdigest())
        self.assertEqual(data['candidate']['inode'], self.ready.stat().st_ino)
        self.assertEqual(data['new_unallocated_bytes'],grow.M)
        self.assertEqual(data['recovery_lba'],272+grow.M//512)
        self.assertFalse(data['grow_authorized'])
        self.assertFalse(data['confirmed_guest_copy'])
        self.assertIsNone(data['future_data_available_kib'])
        script = maintenance.probe(params)
        for key in ('disk','checksum','launcher'):
            self.assertNotIn(data['candidate'][key],script)
        self.assertNotIn('@', script)
        with self.assertRaisesRegex(ValueError,'capacity plan'):
            maintenance.capacity_plan(before,after,dict(params,maximum=params['maximum']+1))

    def test_private_bundle_cli(self):
        trial = self.tmp/'new.raw'
        result = subprocess.run([sys.executable,'-IB',grow.HERE/'grow.py',self.source,
            '--new-copy',trial,'--cold-sha256',SHA,'--add-mib','1','--reserve-mib','0'],
            capture_output=True,text=True,check=True)
        self.assertEqual(json.loads(result.stdout)['phase'],'gpt_only')
        target = self.tmp/'private-pair'
        calls = []
        argv=['maintenance.py','--image',str(self.tmp/'mock-recovery'),
              '--old-kit',str(self.tmp/'c'),'--new-kit',str(self.tmp/'d'),
              '--old-raw',str(self.source),'--new-raw',str(trial),'--output',str(target)]
        # Only the image checker is a stand-in. No real image, kit or state.
        previous = os.umask(0o077)
        try:
            with patch.object(pair,'checker',return_value=lambda img,kit:calls.append(kit)), \
                 patch.object(sys,'argv',argv), redirect_stdout(StringIO()) as output:
                maintenance.main()
        finally:
            os.umask(previous)
        self.assertEqual(calls,[self.tmp/'c',self.tmp/'d'])
        self.assertIn('YUDI_MAINTENANCE_ONLY',output.getvalue())
        self.assertNotIn('/data/',output.getvalue())
        for name in ('SHA256SUMS','capacity.json','guest-probe.sh','select-maintenance.sh'):
            self.assertEqual((target/name).stat().st_mode&0o777,0o600)
        subprocess.run(['sha256sum','--quiet','-c','SHA256SUMS'],cwd=target,check=True)
        self.assertFalse(json.loads((target/'capacity.json').read_text())['grow_authorized'])

    def test_mismatched_maintenance_copy(self):
        with self.new.open('r+b') as f:
            f.seek(len(DATA))
            f.write(b'unsafe')
        with self.assertRaisesRegex(ValueError,'exact relocation'):
            maintenance.compare(*self.bindings,self.source,self.new)


class Apple(Temporary):
    # Substitute only external programs. The script conditions and plist
    # extraction paths are identical to the generated read-only probe.
    def setUp(self):
        super().setUp()
        self.params = dict(whole=58589934592,current=44107001856,maximum=52696936448,
                           recovery=5368672256,data='DATA-ID',store='STORE-ID')
        self.script = maintenance.probe(self.params)
        self.assertNotIn('sudo',self.script)
        self.log = self.tmp/'calls'
        commands = {'uname':'echo Darwin',
            '/usr/sbin/diskutil':r'''echo "$*" >> "$CALLS"
case "$*" in
 "info -plist /System/Volumes/Data") echo data ;;
 "apfs list -plist disk12") echo apfs ;;
 "list -plist disk6") echo gpt ;;
 "apfs resizeContainer disk6s2 limits")
    test "$CASE" != denied || exit 1
    echo ' Current Physical Store partition size on map:   44.1 GB (44107001856 Bytes)'
    case "$CASE" in
      short) echo ' Maximum (constrained): 44.1 GB (44107001856 Bytes)' ;;
      ambiguous) echo ' Maximum: 52.6 GB (52696936448 Bytes)'; echo ' Maximum: 52 GB' ;;
      *) echo ' Maximum (constrained): 52.6 GB (52696936448 Bytes)' ;;
    esac ;;
 *) exit 91 ;;
esac''',
            '/usr/bin/plutil':r'''read scope
size=44107001856
if test "$CASE" = final; then size=52696936448; fi
case "$scope:$2" in
 data:MountPoint) echo /System/Volumes/Data ;;
 data:VolumeUUID) echo DATA-ID ;;
 data:APFSContainerReference) echo disk12 ;;
 apfs:Containers.0.ContainerReference) echo disk12 ;;
 apfs:Containers.0.PhysicalStores.0.DiskUUID)
    test "$CASE" != foreign && echo STORE-ID || echo OTHER-ID ;;
 apfs:Containers.0.PhysicalStores.0.Size|apfs:Containers.0.CapacityCeiling) echo "$size" ;;
 apfs:Containers.0.PhysicalStores.0.DeviceIdentifier) echo disk6s2 ;;
 apfs:Containers.0.PhysicalStores.1.DeviceIdentifier) test "$CASE" = fusion && echo disk7s2 || exit 1 ;;
 gpt:AllDisksAndPartitions.0.DeviceIdentifier) echo disk6 ;;
 gpt:AllDisksAndPartitions.0.Size) test "$CASE" != old && echo 58589934592 || echo 50000000000 ;;
 gpt:AllDisksAndPartitions.0.Partitions.1.Size)
    test "$CASE" != gptonly && echo "$size" || echo 52696936448 ;;
 gpt:AllDisksAndPartitions.0.Partitions.1.DeviceIdentifier) echo disk6s2 ;;
 gpt:AllDisksAndPartitions.0.Partitions.2.DeviceIdentifier) echo disk6s3 ;;
 gpt:AllDisksAndPartitions.0.Partitions.2.Size) echo 5368672256 ;;
 *) exit 1 ;;
esac''',
            '/bin/df':"echo '/dev/disk12s5 51461852 9800000 7421936 50% /System/Volumes/Data'"}
        for index, (cmd, body) in enumerate(commands.items()):
            file = self.tmp/('stub'+str(index))
            file.write_text('#!/bin/sh\n'+body+'\n')
            file.chmod(0o700)
            self.script = self.script.replace(cmd,str(file))

    def replay(self, case, action='--limits', ok=False):
        self.log.write_bytes(b'')
        result = subprocess.run(['sh','-s','--',action],input=self.script,text=True,timeout=3,
                                capture_output=True,env=dict(os.environ,CALLS=str(self.log),CASE=case))
        self.assertEqual(result.returncode,0 if ok else 2,result.stdout+result.stderr)
        self.assertNotIn('-ID',result.stdout+result.stderr)
        commands = self.log.read_text().splitlines()
        self.assertTrue(all('resizeContainer' not in cmd or cmd == 'apfs resizeContainer disk6s2 limits'
                            for cmd in commands))
        return result.stdout, commands

    def test_limits(self):
        output, _ = self.replay('ok',ok=True)
        self.assertIn('limits_match store=disk6s2',output)
        for case in ('old','foreign','fusion'):
            with self.subTest(case=case):
                _, cmds = self.replay(case)
                self.assertFalse(any('limits' in cmd for cmd in cmds))
        for case in ('short','ambiguous','denied'):
            with self.subTest(case=case):
                self.assertIn('unknown=limits', self.replay(case)[0])

    def test_no_write_action(self):
        output, commands = self.replay('ok','--grow')
        self.assertIn('unknown=action',output)
        self.assertFalse(commands)

    def test_actual_capacity_required(self):
        self.replay('gptonly','--verify')
        output, cmds = self.replay('final','--verify',True)
        self.assertIn('data_available_kib=7421936',output)
        self.assertFalse(any('resizeContainer' in cmd for cmd in cmds))


if __name__ == '__main__':
    unittest.main()
