"""Replay bridge ownership and presentation transitions without a tablet."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class DisplayBridge(unittest.TestCase):
    def test_shared_only(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "bridge"
            log = Path(tmp) / "frames.csv"
            subprocess.run(["cc", "-std=gnu11", "-O2", "-I", root / "source/graphics/display-bridge",
                            root / "tests/display_bridge.c", "-o", exe], check=True)
            subprocess.run([exe], check=True, timeout=5, env=dict(os.environ, YUDI_GPU_FRAME_LOG=str(log)))
            rows = log.read_text().splitlines()
            self.assertEqual(rows[0], "boottime_ns,serial,source,blit,upload_total")
            self.assertEqual([r.split(",", 1)[1] for r in rows[1:]],
                             [f"{s},shared,1,0" for s in [2**32 - 1, 1, 2, 3]])
