# SPDX-License-Identifier: MIT
"""The host's end of the sound, on a file in place of /dev/xnu-shm."""
from pathlib import Path
import mmap
import signal
import struct
import subprocess as sp
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]


class Sound(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.TemporaryDirectory()
        cls.exe = Path(cls.dir.name)/'yudi-sound'
        sp.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-O1', '-g', '-fsanitize=address,undefined', '-fno-sanitize-recover=all',
                ROOT/'tools/boot-menu/sound/yudi-sound.c', '-o', cls.exe, '-lm'], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.dir.cleanup()

    def play(self, runs, *options):
        """runs: blocks of frames that macOS writes, 10 ms apart."""
        with tempfile.TemporaryDirectory() as d:
            ring, out = Path(d)/'ring', Path(d)/'out'
            ring.write_bytes(bytes(65536))
            with ring.open('r+b') as f, mmap.mmap(f.fileno(), 65536) as m, out.open('wb') as o:
                p = sp.Popen([self.exe, '--device', ring, *options], stdout=o, stderr=sp.PIPE, text=True)
                written = 0
                for run in runs:
                    m[16:24] = struct.pack('<Q', struct.unpack('<Q', m[16:24])[0]+1)
                    m[0:4] = struct.pack('<I', 0x31444e53)
                    time.sleep(0.05)
                    for block in run:
                        for i, frame in enumerate(block):
                            at = 4096+(written+i) % 8192*4
                            m[at:at+4] = struct.pack('<2h', *frame)
                        written += len(block)
                        m[8:16] = struct.pack('<Q', written)
                        time.sleep(0.01)
                    time.sleep(0.05)
                    m[0:4] = bytes(4)
                    time.sleep(0.05)
                p.send_signal(signal.SIGTERM)
                said = p.communicate(timeout=10)[1]
                self.assertEqual(p.returncode, 0, said)
            return out.read_bytes(), said

    def test_order_fade_and_restart(self):
        steady = [[(16000, -8000)]*480]*40
        data, said = self.play([steady, steady[:5]], '--gain', '0')
        got = list(struct.iter_unpack('<2h', data))
        self.assertIn(f'played={45*480} lost=0 starts=2 gain=0 quad=0', said)
        self.assertEqual(len(got), 45*480)
        self.assertEqual((got[0], got[9600], got[40*480-1]), ((0, 0), (16000, -8000), (16000, -8000)))
        self.assertEqual(got[4800], (8000, -4000))
        self.assertTrue(all(a[0] <= b[0] for a, b in zip(got[:9600], got[1:9601])))
        self.assertEqual(got[40*480], (0, 0))  # a new start fades in again

    def test_speaker_format_and_default_level(self):
        data, _ = self.play([[[(32767, -32768)]*480]*30], '--quad')
        got = list(struct.iter_unpack('<4i', data))
        self.assertEqual(len(got), 30*480)
        left, right = got[-1][:2]
        self.assertEqual(got[-1], (left, right, left, right))
        self.assertLessEqual(max(abs(x) for f in got for x in f), (1 << 23)//100+1)  # 40 dB down
        self.assertGreater(left, 80000)

    def test_lapped(self):
        data, said = self.play([[[(1, 1)]*100, [(2, 2)]*8192, [(3, 3)]*9000, [(4, 4)]*100]], '--gain', '0')
        self.assertIn('lost=9000', said)
        self.assertEqual(len(data), (100+8192+100)*4)

    def test_refuses(self):
        for bad in (['--gain', '6'], ['--gain', 'x'], ['--loud'], ['--device', '/dev/null'], ['--device', '/nowhere']):
            self.assertNotEqual(sp.run([self.exe, *bad], capture_output=True, timeout=5).returncode, 0, bad)


if __name__ == '__main__':
    unittest.main()
