# SPDX-License-Identifier: GPL-2.0-or-later
"""Use a local, digest-checked d9236a8 runtime. No network or device."""
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT/'tools/boot-menu/rec-headroom'
API = runpy.run_path(str(HERE/'stage.py'))
DEFAULT = ROOT/'out/guest-ci-inputs/m2v-vendor-local/crates/metal2vulkan-runtime/src/memory/ready.rs'
OUT = ROOT/'out/rec-headroom-1228'


def methods(text):
    result = []
    for name in ('readying_at', 'lacking', 'keep_ahead', 'wait_for'):
        signature = '    fn '+name+'('
        if text.count(signature) != 1:
            raise ValueError('ambiguous method: '+name)
        start = text.index(signature)
        end = text.index('\n    }', start)
        result.append(text[start:end+6])
    return '\n'.join(result)


class Headroom(unittest.TestCase):
    def test_source(self):
        old = (ROOT/API['MEMORY']).read_bytes()
        with self.assertRaises(ValueError):
            API['project'](old+b'\n')
        edit = API['project'](old)
        self.assertEqual(edit.replace(API['GUARD'].encode(), b''), old)
        self.assertIn(b'fn wait_for(', edit)

    def test_worker(self):
        ready = Path(os.environ.get('YUDI_READY_RS', DEFAULT))
        if not ready.exists() and 'YUDI_READY_RS' not in os.environ:
            self.skipTest('set YUDI_READY_RS to the pinned upstream memory/ready.rs')
        data = ready.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), API['READY'])
        OUT.mkdir(mode=0o700, parents=True, exist_ok=True)
        with TemporaryDirectory(dir=OUT) as tmp:
            work = Path(tmp)
            proof = API['stage'](work/'stage')
            print(json.dumps(proof, sort_keys=True), flush=True)
            candidate = (work/'stage'/API['MEMORY']).read_text()
            fixture = (HERE/'replay.rs').read_text()
            self.assertEqual(fixture.count('    // REAL_METHODS'), 1)
            (work/'main.rs').write_text(fixture.replace('    // REAL_METHODS', methods(candidate)))
            (work/'ready.rs').write_bytes(data)
            env = {k: v for k, v in os.environ.items() if k != 'YUDI_REC_DEFER_AHEAD'}
            env['TMPDIR'] = str(work)
            for mode in ('default', 'deferred'):
                if mode == 'deferred':
                    env['YUDI_REC_DEFER_AHEAD'] = '1'
                subprocess.run(['rustc', '--edition=2024', '-Ccodegen-units=1', '-Dwarnings',
                                'main.rs', '-o', mode], cwd=work, env=env, check=True, timeout=40)
                subprocess.run([work/mode, mode], cwd=work, env=env, check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
