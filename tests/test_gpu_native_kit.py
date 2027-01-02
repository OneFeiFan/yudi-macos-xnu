# SPDX-License-Identifier: MIT
"""Native payload and isolated GPU service checks. No device access."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT/'tools/gpu-native/build'
KIT = runpy.run_path(str(BUILD/'kit.py'))
SHELL = shutil.which('mksh') or 'sh'


class Kit(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)

    def test_native_driver_manifests(self):
        import json
        kc = runpy.run_path(str(BUILD/'native-kc.py'))
        gpu = runpy.run_path(str(BUILD.parent/'guest/stage.py'))
        expected = {
            'YudiGpu': sorted(Path(n).stem for n in (*gpu['CORE'], *gpu['OURS']) if n.endswith('.cpp')),
            'XnuEthernet': ['controller-probe', 'scan-guest', 'scan-client', 'station-probe', 'XnuEthernet'],
            'XnuBluetooth': ['XnuBluetooth', 'QbtTty'],
            'XnuUsb': ['XnuUsb', 'channel'],
        }
        inputs = []
        for name in kc['DRIVERS']:
            objects = [self.d/(n+'.o') for n in expected.get(name, [name])]
            for path in objects:
                path.touch()
            item = self.d/(name+'.objects.json')
            item.write_text(json.dumps(list(map(str, objects))))
            inputs.append(item)
        specs = {p.stem: json.loads(p.read_bytes()) for p in kc['driver_specs'](inputs, self.d)}
        self.assertEqual(list(specs), list(kc['DRIVERS']))
        self.assertIn('org.xnulinux.driver.YudiGpu', specs['XnuDisplay']['libraries'])
        wifi = specs['XnuEthernet']
        self.assertEqual([v['slots'] for v in wifi['vtable']], [400, 471, 684])
        self.assertEqual(wifi['personalities']['YudiWifiAbi']['IOResourceMatch'], 'YudiXnu0Gate')
        inputs[0], inputs[1] = inputs[1], inputs[0]
        with self.assertRaisesRegex(ValueError, 'objects for XnuCPU'):
            kc['driver_specs'](inputs, self.d)

    def test_exact_inventory(self):
        import json
        files = KIT['sources'](self.d)
        original = json.loads(KIT['LOCK'].read_bytes())['files']
        self.assertEqual(set(original) | KIT['ADDED'], set(files))
        self.assertFalse(set(original) & KIT['ADDED'])
        lock = json.loads((ROOT/'manifests/native-components.json').read_bytes())['files']
        self.assertEqual(set(lock), set(files))
        self.assertEqual(len(files), 19)
        for n, p in KIT['SCRIPTS'].items():
            self.assertEqual(KIT['sha'](p), lock[n])
        for n in ('start.sh', 'bin/xm2v-hostcall', 'bin/yudi-tu-server', 'lib/libxnu_m2v.so'):
            self.assertNotIn(n, files)

    def test_isolation_and_mixed_components(self):
        import json
        from unittest.mock import patch
        files = KIT['sources'](self.d)
        for name in KIT['FILES']:
            files[name].parent.mkdir(exist_ok=True, parents=True)
            files[name].write_text(name)
        lock = {n:KIT['sha'](p) for n,p in files.items()}
        (self.d/'start.sh').write_text('old')
        output = self.d/'payload'
        pinned = self.d/'lock.json'
        pinned.write_text(json.dumps(dict(files=lock)))
        receipt = b'{"bootable":false}'
        with patch.dict(KIT['assemble'].__globals__, LOCK=pinned), patch.dict(
                KIT['REC'], prepare=lambda *args: receipt):
            KIT['assemble'](self.d, output)
            self.assertFalse((output/'start.sh').exists())
            with self.assertRaises(ValueError):
                KIT['assemble'](self.d, output)
            for name in files:
                path = output/name
                original = path.read_bytes()
                path.write_bytes(b'stale')
                with self.subTest(name=name), self.assertRaises(ValueError):
                    KIT['verify'](output, receipt)
                path.write_bytes(original)
            (output/'start.sh').write_text('stale')
            with self.assertRaises(ValueError):
                KIT['verify'](output, receipt)
            files['modules/yudi_gpu.ko'].unlink()
            with self.assertRaises(ValueError):
                KIT['assemble'](self.d, self.d/'other')
            self.assertFalse((self.d/'other').exists())

    def test_service_script(self):
        state, here = self.d/'state', self.d/'kit'
        state.mkdir()
        (here/'bin').mkdir(parents=True)
        shutil.copy(shutil.which('sleep'), here/'bin/yudi-gpu')
        env = dict(os.environ, YUDI_GPU_MODULE=str(state))    # as if the module were there

        def run(action):
            return sp.run([SHELL, BUILD/'gpu.sh', action, here, state], env=env, capture_output=True, text=True)
        self.assertNotEqual(run('start').returncode, 0)       # sleep without a time ends at once, as KGSL's refusal would
        self.assertIn('service=stopped', run('status').stdout)
        # one that stays
        (here/'bin/yudi-gpu').unlink()
        (self.d/'stay.c').write_text('#include <unistd.h>\nint main(void) {puts_("yudi-gpu: chip");for(;;)pause();}\n'.replace('puts_("yudi-gpu: chip");', 'write(1,"yudi-gpu: chip\\n",15);'))
        sp.run(['cc', '-w', self.d/'stay.c', '-o', here/'bin/yudi-gpu'], check=True)
        try:
            started = run('start')
            self.assertEqual(started.returncode, 0, started.stderr)
            self.assertIn('YUDI_GPU_SERVICE pid=', started.stdout)
            self.assertIn('already', run('start').stdout)
            self.assertIn('yudi-gpu: chip', run('status').stdout)
        finally:
            self.assertEqual(run('stop').returncode, 0)
        time.sleep(0.1)
        self.assertIn('service=stopped', run('status').stdout)


if __name__ == '__main__':
    unittest.main()
