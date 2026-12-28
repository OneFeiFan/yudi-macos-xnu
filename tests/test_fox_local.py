# SPDX-License-Identifier: MIT
"""Synthetic session and private REC pairing. No device, KC, account or network."""
import argparse
from contextlib import ExitStack
import io
import json
from pathlib import Path
import runpy
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
api = runpy.run_path(str(ROOT/'tools/boot-menu/rec-local.py'))
validate = runpy.run_path(str(ROOT/'tools/device-launch/bind-candidate.py'))['validate_disk']
digest = api['digest']


class LocalSet(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.state, self.kit, self.saved = (self.base/x for x in ('state','download','private'))
        self.prepared = self.state/'prepared'
        self.prepared.mkdir(parents=True)
        self.fw = self.state/'firmware'
        for group, names in api['names']().items():
            for name in names:
                f = self.state/group/name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(name.encode())
        (self.fw/'extra-private-file').write_bytes(b'private')
        (self.kit/'guest/release').mkdir(parents=True)
        (self.kit/'guest/release/yudi-payload.img').write_bytes(b'payload')
        (self.kit/'SHA256SUMS').write_text('fixture\n')
        tag = 'zero-diag-installer-'+'a'*16
        self.session = dict(stage='started', observed_tag=tag, tag=tag, serial='private-serial',
                            dir='/data/local/tmp/yudi-kit-'+'1'*20, inode=99, bytes=1024,
                            app='com.anland.consumer.yudisafefence')
        self.build()

    def build(self, duplicate=False, change=False, contents=None):
        r = self.session
        disk = r['dir']+'/work.img'
        probe = f'''disk={disk}
test "$(stat -c '%h %i %s' "$disk")" = "1 99 1024" || fail 'different'
root_uuid={'a'*32} boot_uuid={'b'*32} preboot_uuid={'c'*32}
'''
        files = {'GRAPHICS':b'b13\n', 'MACOS-BUILD':b'26B123\n',
                 'WORK-DISK':(disk+'\n').encode(), 'boot-probe.sh':probe.encode()}
        bound = {**files,'guest/yudi-payload.img':b'payload','firmware/trustcache.bin':b'trustcache.bin'}
        if contents:
            bound.update(contents)
            files = dict(bound)
        sums = ''.join(digest(v)+'  '+k+'\n' for k,v in bound.items()).encode()
        files['sha256.installed'] = sums
        if change:
            files['boot-probe.sh'] += b'# stale\n'
        files['start.sh'] = ('''test "$(sha256sum sha256.installed | cut -d ' ' -f1)" = '''+digest(sums)+
                             f'\nexport YUDI_WORK_DISK={disk} YUDI_CONSUMER={r["app"]}\nexit 99\n').encode()
        launcher = r['launcher'] = digest(files['start.sh'])
        rev = 'kit-'+launcher[:16]
        (self.prepared/'candidate.conf').write_text(f'revision={rev}\nlauncher_sha256={launcher}\n')
        arc = self.prepared/(rev+'.tar.gz')
        with tarfile.open(arc, 'w:gz') as tar:
            for name in list(files)+(['WORK-DISK'] if duplicate else []):
                info = tarfile.TarInfo('./'+name)
                info.size = len(files[name])
                tar.addfile(info,io.BytesIO(files[name]))
        r['archive'] = api['sha'](arc)
        self.write_record()

    def write_record(self):
        (self.state/'session.json').write_text(json.dumps(self.session))

    def options(self, reuse=False, **extra):
        options = dict.fromkeys((*api['IDS'], 'check','core_only','firmware','rec_scan_pair',
                                 'recovery_wifi','network_dns','disk_image','rec_guest',
                                 'rec_inputs','rec_state','rec_local','save_rec_local'))
        options['output'] = self.base/'new'
        if reuse:
            options['rec_local'] = self.saved
        else:
            options.update(rec_state=self.state, save_rec_local=self.saved, rec_guest=self.state/'guest',
                           rec_inputs=tuple(self.state/k for k in ('bridge','image','pen','scan')))
        options.update(extra)
        return argparse.Namespace(**options)

    def setup_pair(self, **kw):
        a = self.options(**kw)
        with ExitStack() as stack:
            publish = api['configure'](a,self.kit,stack,validate)
            publish()
        return a

    def test_round_trip_and_directory_move(self):
        a = self.setup_pair()
        self.assertEqual(a.consumer,self.session['app'])
        self.assertFalse((self.saved/'firmware/extra-private-file').exists())
        self.assertNotIn('private-serial',(self.saved/'local.json').read_text())
        self.assertEqual(self.saved.stat().st_mode & 0o777, 0o700)
        self.saved = self.saved.rename(self.base/'moved')
        self.state.rename(self.base/'unavailable')
        b = self.setup_pair(reuse=True)
        for k in api['IDS']:
            self.assertEqual(getattr(a,k),getattr(b,k))
        self.assertEqual(b.firmware,self.saved/'firmware')

    def test_fail_before_publication(self):
        with ExitStack() as stack:
            api['configure'](self.options(),self.kit,stack,validate)
            self.assertFalse(self.saved.exists())
        self.assertFalse(list(self.base.glob('.rec-*')))
        self.saved.mkdir()
        with self.assertRaisesRegex(ValueError,'separate new'):
            self.setup_pair()

    def test_wrong_original(self):
        for field, bad in (('observed_tag',''),('inode',1),('bytes',4096),
                           ('archive','0'*64),('app','com.anland.consumer')):
            with self.subTest(field=field):
                old=self.session[field]
                self.session[field]=bad
                self.write_record()
                with self.assertRaises(ValueError):
                    self.setup_pair()
                self.session[field]=old
        self.write_record()
        (self.kit/'guest/release/yudi-payload.img').write_bytes(b'wrong version')
        with self.assertRaisesRegex(ValueError,'different original'):
            self.setup_pair()

    def test_duplicate_or_stale_member(self):
        for kw in ({'duplicate':True},{'change':True}):
            self.build(**kw)
            with self.assertRaises(ValueError):
                self.setup_pair()

    def test_changed_private_inputs_and_kit(self):
        self.setup_pair()
        f=self.kit/'SHA256SUMS'
        f.write_text('new kit\n')
        with self.assertRaisesRegex(ValueError, 'different installer'):
            self.setup_pair(reuse=True)
        f.write_text('fixture\n')
        (self.saved/'guest/kc.bin').write_bytes(b'other')
        with self.assertRaisesRegex(ValueError, 'changed local set'):
            self.setup_pair(reuse=True)
        (self.saved/'local.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'receipt mismatch'):
            self.setup_pair(reuse=True)

    def test_release_pair_preflight(self):
        # Only the recovery image decoder is replaced here. The packager,
        # control receipts and runtime content checks run on local fixtures.
        pair=runpy.run_path(str(ROOT/'tools/boot-menu/input-pair.py'))
        folder=self.state/'image'
        display='system/bin/yudi-native-display'
        program=folder/'kit/device/xiaomi/yudi/recovery/root'/display
        program.write_bytes(b'YUDI_REC_ACCESSIBILITY=1')
        ram={k:digest(k.encode()) for k in pair['RAM_FILES']}
        ram[display]=api['sha'](program)
        image=digest(b'one')
        extra={'bin/display-bridge':b'bridge','firmware/kc.bin':b'guest'}
        receipt=dict(schema=1,protocol=pair['WIRE'],recovery_sha256=image,
                     bridge_sha256=digest(b'bridge'),kc_sha256=digest(b'guest'))
        extra['REC-INPUT.json']=json.dumps(receipt).encode()
        extra['REC-INPUT.sha256']=''.join(v+'  /'+k+'\n' for k,v in ram.items()).encode()
        self.build(contents=extra)
        control=runpy.run_path(str(ROOT/'tools/prepare-kit.py'))
        control['recovery_commands'](self.prepared,self.session['launcher'])
        pair['check_image']=lambda root:(image,ram)
        load=runpy.run_path
        def selected(path,*args,**kw):
            if Path(path)==ROOT/'tools/boot-menu/input-pair.py':
                return pair
            return load(path,*args,**kw)
        with patch.object(runpy,'run_path',side_effect=selected):
            r=api['check_pair'](folder,self.prepared)
            self.assertEqual(r['shortcut'],'compiled')
            self.assertEqual(r['wifi'],'diagnostic')
            self.assertEqual(r['ramdisk'],11)
            image=digest(b'other')
            with self.assertRaisesRegex(ValueError,'wrong recovery image'):
                api['check_pair'](folder,self.prepared)
            with (self.prepared/'recovery.sh').open('a') as script:
                script.write('verify select-kit.sh '+'0'*64+'\n')
            with self.assertRaisesRegex(ValueError,'ambiguous transfer checksum'):
                api['check_pair'](folder,self.prepared)

    def test_path_and_options(self):
        for k,v in (('disk_inode',2),('consumer',self.session['app']),('network_dns','auto'),
                    ('rec_state',self.state),('rec_guest',self.state/'guest')):
            with self.subTest(k=k), self.assertRaises(ValueError):
                self.setup_pair(reuse=True, **{k:v})
        f=self.fw/'kc.bin'
        f.rename(self.base/'kc')
        f.symlink_to(self.base/'kc')
        with self.assertRaisesRegex(ValueError,'regular files'):
            self.setup_pair()


if __name__ == '__main__':
    unittest.main()
