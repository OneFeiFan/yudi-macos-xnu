"""The panel recorder and the DMA-BUF recorder must be independent."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HELPER = Path(__file__).resolve().parents[1] / "source/yudi-integration/diagnostics/capture-gpu-first-frame.sh"


class FirstFrame(unittest.TestCase):
    def test_panel_wait_is_off_source_path(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            (out / "frame-source").write_text(f"{out}/test\n{os.getpid()}\nother-generation\n")
            (out / "test.frames.csv").write_text("1024,3,shared,1,0\n")
            dumpsys = out / "dumpsys"
            dumpsys.write_text("#!/bin/sh\nexit 0\n")
            dumpsys.chmod(0o700)
            panel = out / "screencap"
            panel.write_text("""#!/bin/sh
set -eu
# Complete only after shared sampling. Sequential capture cannot pass.
sample=$(dirname "$2")
for i in $(seq 1 80); do
    test ! -e "$sample/finished" || exit 2
    if test -s "$sample/after.csv"; then
        printf 'test panel' > "$2"
        exit "$RESULT"
    fi
    sleep .01
done
exit 3
""")
            panel.chmod(0o700)
            for mode, result in [("first-frame", 0), ("pixel-preflight", 1)]:
                subprocess.run(["sh", str(HELPER), str(out), mode], check=True, timeout=5,
                               env=dict(os.environ, RESULT=str(result), PATH=f"{out}:{os.environ['PATH']}"))
                sample = out / mode
                status = (sample / "status.log").read_text()
                self.assertIn("buffers=bridge_changed", status)
                self.assertIn("pixel_frame_pair=unverified_buffered_csv", status)
                self.assertTrue((sample / "finished").exists())
                self.assertIn("panel=unavailable" if result else "panel=captured", status)
                self.assertEqual((sample / "panel.png").exists(), result == 0)
                self.assertEqual((sample / "panel.png.part").exists(), result != 0)
