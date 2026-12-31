#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline tests for the REC data collector. No build inputs or device needed."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SHARED = runpy.run_path(str(ROOT/'tools/gpu-native/launch/shared.py'))
STAGE = runpy.run_path(str(ROOT/'tools/reproduce/host/shared.py'))
DISK = '/data/local/tmp/yudi-test/work.img'


def record(data, mode='0600'):
    return dict(sha256=sha256(data).hexdigest(), mode=mode)


class SharedFiles(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name).resolve()
        self.args = SimpleNamespace(shared=root/'shared', host=root/'host',
                                    modules=root/'modules', wifi=root/'wifi',
                                    firmware=None, work_disk=DISK, output=root/'out/target')
        for d in ('shared/lib', 'modules', 'host/bin', 'wifi/rec-wifi', 'manifests'):
            (root/d).mkdir(parents=True)
        self.shared = root/'shared/lib/libtest.so'
        self.shared.write_bytes(b'library')
        self.shared.chmod(0o600)
        self.disk = root/'shared/WORK-DISK'
        self.disk.write_bytes(SHARED['disk_line'](DISK))
        self.disk.chmod(0o600)
        self.lock = {'lib/libtest.so': record(b'library'),
                     'WORK-DISK': dict(mode='0600', sha256=None)}
        files = {}
        for name, source in [('modules/host.ko', 'modules/host.ko'), ('bin/ui', 'host/bin/ui'),
                             ('rec-wifi/link.sh', 'wifi/rec-wifi/link.sh')]:
            (root/source).write_bytes(name.encode())
            files[name] = record(name.encode())['sha256']
        files['firmware/test.bin'] = record(b'example')['sha256']
        self.profile = dict(schema='yudi-desktop-v1', files=files)

    def collect(self):
        with patch.dict(SHARED['collect'].__globals__, ROOT=self.root, catalog=lambda: self.lock,
                        desktop=lambda: self.profile), \
                redirect_stdout(StringIO()):
            return SHARED['collect'](self.args)

    def test_inventory(self):
        rows = SHARED['catalog']()
        native = json.loads((ROOT/'manifests/native-components.json').read_text())['files']
        self.assertEqual((len(rows), len(native), len(rows.keys() & native.keys())), (55, 17, 0))
        packages = json.loads((ROOT/'tools/reproduce/host/runtime-ubuntu.json').read_text())
        names = [name for entry in packages.values() for name in entry['files']]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(set(names) <= rows.keys())

    def test_missing_never_falls_back(self):
        self.shared.unlink()
        (self.args.host/'test.bin').write_bytes(b'example')
        self.assertFalse(self.collect())
        receipt = json.loads((self.args.output/'receipt.json').read_text())
        self.assertFalse(receipt['bootable'] or receipt['complete'])
        self.assertEqual(receipt['missing'], ['firmware/test.bin', 'lib/libtest.so'])
        self.assertFalse((self.args.output/'files/firmware/test.bin').exists())
        with self.assertRaises(ValueError):
            self.collect()

    def test_complete_is_data_only(self):
        self.args.firmware = self.root
        (self.root/'test.bin').write_bytes(b'example')
        self.assertTrue(self.collect())
        receipt = json.loads((self.args.output/'receipt.json').read_text())
        self.assertTrue(receipt['complete'])
        self.assertFalse(receipt['bootable'])
        self.assertEqual(len(receipt['files']), 6)
        for name, rule in receipt['files'].items():
            f = self.args.output/'files'/name
            self.assertEqual(record(f.read_bytes(), format(f.stat().st_mode & 0o777, '04o')), rule)
        self.assertEqual(receipt['files']['bin/ui']['mode'], '0700')

    def test_desktop_uses_direct_host_and_firmware_inputs(self):
        self.args.firmware = self.root/'firmware'
        self.args.firmware.mkdir()
        (self.args.firmware/'test.bin').write_bytes(b'example')
        for name in ('bin/yudi-gpu-probe', 'rec/yudi-bt', 'firmware/kc.bin'):
            item = (self.root if name.startswith('firmware/') else self.args.host)/name
            item.parent.mkdir(parents=True, exist_ok=True)
            item.write_bytes(name.encode())
            self.profile['files'][name] = record(name.encode())['sha256']
        self.assertTrue(self.collect())
        receipt = json.loads((self.args.output/'receipt.json').read_text())
        self.assertEqual(receipt['profile'], 'yudi-desktop-v1')
        for name, pin in self.profile['files'].items():
            self.assertEqual(receipt['files'][name]['sha256'], pin)
        self.args.output = self.root/'out/bad'
        (self.args.host/'rec/yudi-bt').write_bytes(b'previous')
        with self.assertRaisesRegex(ValueError, 'changed component rec/yudi-bt'):
            self.collect()

    def test_desktop_lock_is_standalone(self):
        profile = SHARED['desktop']()
        self.assertEqual(len(profile['files']), 17)
        self.assertNotIn('overrides', profile)
        local = self.root/'manifests/native-components.json'
        with patch.dict(SHARED['desktop'].__globals__, ROOT=self.root):
            local.write_text(json.dumps(profile))
            self.assertEqual(SHARED['desktop'](), profile)
            del profile['files']['firmware/kc.bin']
            local.write_text(json.dumps(profile))
            with self.assertRaisesRegex(ValueError, 'desktop profile'):
                SHARED['desktop']()

    def test_reject_untrusted_inputs(self):
        for path in ('../work.img', '/data/local/tmp/../work.img', DISK+'\n', '/dev/block/sda'):
            with self.assertRaises(ValueError):
                SHARED['disk_line'](path)
        self.disk.write_bytes((DISK.replace('test', 'other')+'\n').encode())
        with self.assertRaisesRegex(ValueError, 'work disk'):
            self.collect()
        self.disk.write_bytes(SHARED['disk_line'](DISK))
        self.shared.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'permissions'):
            self.collect()
        self.shared.chmod(0o600)
        self.shared.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'digest'):
            self.collect()
        self.shared.write_bytes(b'library')
        extra = self.args.shared/'unknown'
        extra.touch()
        with self.assertRaisesRegex(ValueError, 'unexpected shared file'):
            self.collect()
        extra.unlink()
        other = self.root/'outside'
        os.link(self.shared, other)
        with self.assertRaisesRegex(ValueError, 'isolated file'):
            self.collect()
        self.shared.unlink()
        self.shared.symlink_to(other)
        with self.assertRaisesRegex(ValueError, 'symlink'):
            self.collect()
        self.assertFalse(self.args.output.exists())

    def test_bad_native_input_leaves_no_result(self):
        (self.args.host/'bin/ui').write_bytes(b'unexpected')
        with self.assertRaisesRegex(ValueError, 'changed component'):
            self.collect()
        self.assertFalse(self.args.output.exists())

    def test_source_mismatch_is_reported_and_excluded(self):
        stage = STAGE['stage']
        inputs = [('WORK-DISK', self.disk.read_bytes()), ('lib/libtest.so', b'unexpected')]
        with patch.dict(stage.__globals__, ROOT=self.root, sources=lambda *_: inputs,
                        SHARED=dict(STAGE['SHARED'], catalog=lambda: self.lock)), \
                redirect_stdout(StringIO()):
            self.assertFalse(stage(self.args))
        report = json.loads((self.args.output/'receipt.json').read_text())
        self.assertEqual(list(report['mismatched']), ['lib/libtest.so'])
        self.assertEqual(list(report['files']), ['WORK-DISK'])
        self.assertFalse((self.args.output/'files/lib/libtest.so').exists())


if __name__ == '__main__':
    unittest.main()
