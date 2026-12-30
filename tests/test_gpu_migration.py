#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the real installer logic on an isolated, synthetic volume."""
from pathlib import Path
from hashlib import sha256
import os
import subprocess as sp
import tarfile
import tempfile
import unittest

HERE=Path(__file__).resolve().parents[1]/'tools/gpu-native/launch'
F='TurnipMetal.bundle'
BIN='Contents/MacOS/TurnipMetal'
COMPILER='Contents/Resources/libAdrenoCompiler.dylib'


def create(dir, program):
    for rel,body in [(BIN,program),(COMPILER,b'compiler')]:
        p=dir/F/rel
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_bytes(body)


class Migration(unittest.TestCase):
    def simulate(self, wrong=False, reject=False, first=False):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            source=root/'yudi-metal.1234'
            source.mkdir(mode=0o700)
            dest=root/'GPUBundles'
            dest.mkdir()
            if not first:
                create(dest,b'old')
            create(root,b'new')
            sentinel=dest/'XnuCpuMetal.bundle'
            sentinel.write_bytes(b'untouched')
            with tarfile.open(source/'metal.tgz','w:gz') as tar:
                tar.add(root/F,F)
            text=(HERE/'install-metal.sh').read_text()
            # Only platform-specific identity, tooling and paths are substituted.
            text=text.replace('/Library/GPUBundles',str(dest)).replace('/private/var/tmp/',td+'/')
            text=text.replace('$(id -u)','0').replace('$(sw_vers -buildVersion)','26B123')
            text=text.replace('$(stat -f %d ','$(stat -c %d ').replace('$(stat -f \'%u:%Lp\' "$source")','0:700')
            text=text.replace('chown -R root:wheel "$f"',':').replace('\nsync\n','\n:\n')
            text=text.replace('/usr/bin/shasum -a 256','sha256sum').replace('/usr/bin/codesign','check_sign')
            pre='check_sign() { test "$4" != "$dest" || test "$DENY" = 0 || ! grep -qx new "$dest/'+BIN+'"; }\n'
            args=[(source/'metal.tgz').read_bytes(), b'new', b'compiler',b'wrong' if wrong else b'old']
            hashes=[sha256(x).hexdigest() for x in args]
            if first:
                hashes[-1]='absent'
            result=sp.run(['sh','-c',pre+text,'test',*hashes],cwd=source,
                          capture_output=True,env={**os.environ,'DENY':str(int(reject))},text=True)
            self.assertEqual(result.returncode==0, not (wrong or reject),result.stderr)
            self.assertEqual((dest/F/BIN).read_bytes(),b'old' if wrong or reject else b'new')
            self.assertEqual(sentinel.read_bytes(),b'untouched')
            if not wrong and not reject and not first:
                self.assertEqual((source/'previous'/F/BIN).read_bytes(),b'old')
            if reject:
                self.assertEqual((source/'rejected'/F/BIN).read_bytes(),b'new')

    def test_install(self):
        self.simulate(first=True)

    def test_upgrade(self):
        self.simulate()

    def test_refuse_unknown_previous(self):
        self.simulate(wrong=True)

    def test_restore_on_final_check_failure(self):
        self.simulate(reject=True)


if __name__=='__main__':
    unittest.main()
