"""Exercise the actual combo wake gate without sending input to a device."""
import subprocess
import tempfile
import unittest
from pathlib import Path

ROUND = Path(__file__).resolve().parents[1] / 'tools/gpu-b13/combo/abc/diag/round.sh'


class UnlockWake(unittest.TestCase):
    def exercise(self, effect, code):
        script = ROUND.read_text()
        wake = script[script.index("wake_lock()"):script.index('case "$1" in')]
        gate = script.split("unlock-submit)\n", 1)[1].split('nohup setsid', 1)[0]
        with tempfile.TemporaryDirectory() as work:
            p = Path(work)
            (p / "session.sh").write_text("preflight() { :; }\n")
            (p / "setup.sh").write_text('echo "$2 $3" > phase\n')
            (p / "unlock.time").write_text("1\n")
            (p / "phase").write_text("unlock-wait idle\n")
            (p / "b.frames.csv").write_text("123,12,shared,1,0\n")
            (p / "b.bridge.log").write_text("source=shared host_uploads=0 presented=12 idle_repeats=2\n")
            prefix = 'set -eu\no=. s=. t=. q=. b=b\nsleep(){ ' + effect + '; }\n'
            r = subprocess.run(["sh", "-c", prefix+wake+gate], cwd=p, capture_output=True, text=True)
            self.assertEqual(r.returncode, code, r.stderr)
            self.assertEqual((p/"input").read_bytes(), bytes([1,0,42,0,1]+[0]*11+[1,0,42]+[0]*13))
            self.assertEqual((p/"unlock-submit.time").exists(), code == 0)
            self.assertEqual((p/"phase").read_text().strip(), 'unlock active' if code == 0 else 'unlock-wake idle')
            if not code:
                self.assertEqual((p/"unlock-presented").read_text().strip(), '13')

    def test_wake(self):
        self.exercise("echo 'source=shared host_uploads=0 presented=13 idle_repeats=2' >> b.bridge.log", 0)

    def test_repeated(self):
        self.exercise("echo 'source=shared host_uploads=0 presented=12 idle_repeats=3' >> b.bridge.log", 95)

    def test_invalid_path(self):
        for line in ('source=waiting ', 'source=shared host_uploads=1 presented=13',
                     'source=shared host_uploads=0 presented=1'):
            with self.subTest(line=line):
                self.exercise("echo '" + line + "' >> b.bridge.log", 95)

    def test_fault(self):
        self.exercise("touch incident", 42)


if __name__ == "__main__":
    unittest.main()
