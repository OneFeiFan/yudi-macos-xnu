#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild the installer additions inside an isolated, public-input-only tree."""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = Path('tools/boot-menu/rebuild/derived')
OUT = ROOT/'out/rec-derived-1228'
INDEX = '6e7f3733f3230878c67709e90b96e2e86b0d78886f6f462a6b3beae702d4ed39'
RECIPE = ['build.py', 'inputs.json', 'expected.json', 'profiles.json', 'edits.json']
CHECK = '''
from hashlib import sha256
import json, runpy, sys
from pathlib import Path

here = Path.cwd()
def guard(event, args):
    if event in ('subprocess.Popen','socket.connect','os.system'):
        raise RuntimeError('renderer attempted process or network access')
    if event != 'open' or not isinstance(args[0],str):
        return
    p=Path(args[0]).resolve()
    if p.is_relative_to(here/'tools') or p.is_relative_to(Path(sys.base_prefix)):
        return
    raise RuntimeError('renderer accessed an undeclared input')

sys.addaudithook(guard)
results = runpy.run_path(sys.argv[1])['render']()
if not isinstance(results,dict) or not all(isinstance(v,bytes) for v in results.values()):
    raise ValueError('wrong render API')
print(json.dumps({k:sha256(v).hexdigest() for k,v in results.items()},sort_keys=True,indent=2))
'''


class Derived(unittest.TestCase):
    def test_clean(self):
        manifest = (ROOT/SRC/'expected.json').read_bytes()
        self.assertEqual(sha256(manifest).hexdigest(),INDEX)
        inputs = json.loads((ROOT/SRC/'inputs.json').read_bytes())
        OUT.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            clean = Path(tmp)
            for name in [*(SRC/item for item in RECIPE), *map(Path,inputs)]:
                self.assertTrue(name.parts[0]=='tools' and '..' not in name.parts)
                raw=(ROOT/name).read_bytes()
                if str(name) in inputs:
                    self.assertEqual(sha256(raw).hexdigest(),inputs[str(name)])
                (clean/name).parent.mkdir(exist_ok=True,parents=True)
                (clean/name).write_bytes(raw)

            def execute():
                return subprocess.run([sys.executable,'-IB','-c',CHECK,str(SRC/'build.py')],
                                      cwd=clean,capture_output=True,timeout=20)
            result=execute()
            self.assertEqual(result.returncode,0,result.stderr.decode())
            self.assertEqual(result.stdout,manifest)
            items=json.loads(result.stdout)
            self.assertEqual(len(items),16)
            self.assertEqual(items['select-kit.sh'],items['rec/tools/installer/select-kit.sh'])
            self.assertEqual({p.name for p in clean.iterdir()},{'tools'})
            print('clean render:',len(inputs),'public inputs,',len(items),'files match',INDEX)
            # A different control source cannot silently produce the same release.
            control=clean/'tools/installer/select-kit.sh'
            valid=control.read_bytes()
            control.write_bytes(valid+b'\n')
            result=execute()
            self.assertNotEqual(result.returncode,0)
            self.assertIn(b'review changed source',result.stderr)
            control.write_bytes(valid)
            # A stale generated menu digest must fail at the output boundary.
            pin=clean/SRC/'profiles.json'
            data=json.loads(pin.read_bytes())
            data['switch']['init']['launcher']='0'*64
            pin.write_text(json.dumps(data))
            result=execute()
            self.assertNotEqual(result.returncode,0)
            self.assertIn(b'installer delta changed: rec/tools/boot-menu/wifi/queue/init/menu.lock.json',
                          result.stderr)
            print('rejected source drift and foreign session launcher')

    @unittest.skipUnless(os.environ.get('YUDI_DERIVED_REFERENCE'),'optional local reference')
    def test_reference(self):
        import runpy
        source=Path(os.environ['YUDI_DERIVED_REFERENCE']).absolute()
        self.assertEqual(source,source.resolve())
        result=runpy.run_path(str(ROOT/SRC/'build.py'))['render']()
        for name,content in result.items():
            path=source/name
            self.assertEqual(path,path.resolve())
            self.assertTrue(path.is_relative_to(source))
            self.assertTrue(content==path.read_bytes(),msg='different bytes: '+name)
        print('reference comparison:',len(result),'byte-identical files')


if __name__=='__main__':
    unittest.main()
