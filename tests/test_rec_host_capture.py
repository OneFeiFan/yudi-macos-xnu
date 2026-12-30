#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
from pathlib import Path
import runpy
import shlex
import subprocess
import tempfile
import unittest

tool = runpy.run_path(str(Path(__file__).resolve().parents[1]/'tools/guest-tests/accept/record-rec.py'))


class Monitor(unittest.TestCase):
    def test_identity(self):
        args=['serial','11111111-1111-1111-1111-111111111111-1','f'*64,'run']
        c=tool['command'](*args)
        self.assertEqual(c[:5],['adb','-s','serial','shell','-T'])
        subprocess.run(['sh','-n'],input=shlex.split(c[-1])[2],text=True,check=True)
        for i in range(4):
            with self.assertRaises(ValueError):
                tool['command'](*(args[:i]+['a;bad']+args[i+1:]))

    def test_empty_ready_marker(self):
        watch = (Path(__file__).resolve().parents[1]/'tools/guest-tests/accept/watch-rec.sh').read_text()
        with tempfile.TemporaryDirectory() as out:
            marker = Path(out)/'ready'
            for script in (tool['REMOTE'], watch):
                line, = (line for line in script.splitlines() if '"$out/ready"' in line)
                def ready():
                    return subprocess.run(['sh', '-c', 'out=$1; '+line, 'marker', out]).returncode == 0
                self.assertFalse(ready())
                marker.touch()
                self.assertTrue(ready())
                marker.unlink()

    def test_loss(self):
        for suffix,result in [(b'',1),(b'FINISHED 13.44\n',0), (b'FINISHED \n',1),
                              (b'INCIDENT 13.12 scanout_incomplete\nFINISHED 13.44\n',1)]:
            data=b'BOUND test 12.00\nT 12.23 live active\n[12.25] YUDI_SCANOUT_REJECT sid=4\n'+suffix
            with tempfile.TemporaryFile() as out:
                self.assertEqual(tool['record'](data.splitlines(True),out,b'test'),result)
                out.seek(0)
                saved=out.read()
                self.assertIn(b'YUDI_SCANOUT_REJECT sid=4',saved)
                self.assertIn(b'END complete' if b'FINISHED 13.44' in suffix else b'END interrupted',saved)
        with tempfile.TemporaryFile() as out:
            with self.assertRaises(RuntimeError):
                tool['record']([b'BOUND test2 12.00'],out,b'test')


if __name__=='__main__':
    unittest.main()
