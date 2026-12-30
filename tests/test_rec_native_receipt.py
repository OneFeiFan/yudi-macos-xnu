# SPDX-License-Identifier: MIT
"""Native profile and repository regression checks. No firmware or device."""
from pathlib import Path
import runpy
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT/'tools/boot-menu/wifi/native'
REC = runpy.run_path(str(NATIVE/'receipt.py'))
PREFIX = 'org.xnulinux.driver.'
OLD = {PREFIX+'XnuCpuMetal', PREFIX+'XnuDrm'}
NEW = PREFIX+'YudiGpu'
NFS = set(runpy.run_path(str(NATIVE/'pair.py'))['NFS'])
IMPORTS = 'yudi_gpu_attach yudi_gpu_bell yudi_gpu_end yudi_gpu_start'


class NativeReceipt(unittest.TestCase):
    def test_only_one_graphics_path(self):
        base = OLD | {'kernel'}
        entries = NFS | {'kernel', NEW}
        check = REC['check_gpu']
        check(entries, base, {'gpu':True}, IMPORTS)
        invalid = [entries | {item} for item in OLD]
        invalid += [entries - {item} for item in entries]
        for names in invalid:
            with self.subTest(names=names), self.assertRaises(ValueError):
                check(names, base, {'gpu':True}, IMPORTS)
        for proof, imports in [({}, IMPORTS), ({'gpu':False}, IMPORTS), ({'gpu':True}, 'yudi_gpu_start')]:
            with self.assertRaises(ValueError):
                check(entries, base, proof, imports)

    def test_incomplete_cli_is_refused_before_build(self):
        for script, argv in (
            (NATIVE/'pair.py', ['old', 'dest', '--nfs']),
            (NATIVE/'pair.py', ['old', 'dest', '--gpu', 'driver']),
            (NATIVE/'build.py', ['module', 'a', 'b', 'c', 'd', 'dest']),
            (ROOT/'tools/gpu-native/build/kit.py', ['old', 'new', '--put', 'a=b'])):
            result = subprocess.run([sys.executable, '-IB', script, *argv], capture_output=True)
            self.assertEqual(result.returncode, 2, (script, result.stderr))

    def test_retired_packagers_are_absent(self):
        retired = ['magisk', 'tools/gpu-b13', 'tools/build-guest-metal.sh',
                   'tools/build-host-display.sh', 'tools/device-launch/start.sh',
                   'tools/device-launch/host-runtime.sh', 'tools/boot-menu/offline-kit.py',
                   'tools/boot-menu/cpu-core/preboot-kit.py', 'tools/boot-menu/wifi/switch/menu',
                   'source/xnulinux/gpu', 'source/graphics/turnip', 'source/yudi-integration/host',
                   'source/graphics/metal2vulkan', 'source/xnulinux/kexts/XnuCpuMetal',
                   'source/xnulinux/kexts/XnuDrm']
        for name in retired:
            path = ROOT/name
            self.assertFalse(path.is_file() or any(p.is_file() and '__pycache__' not in p.parts
                                                   for p in path.rglob('*')), name)
        self.assertEqual({p.name for p in (ROOT/'.github/workflows').glob('*.y*ml')},
                         {'ci.yml', 'audio-hal.yml'})


if __name__ == '__main__':
    unittest.main()
