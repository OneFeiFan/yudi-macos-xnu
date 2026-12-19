"""B13 offline analysis must keep one boot and count distinct shared frames."""
from pathlib import Path
import runpy
import tempfile
import unittest


FRAMES = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/gpu-b13/frame_gaps.py"))


class B13Capture(unittest.TestCase):
    def test_boot_session_and_run_must_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = "combo-ring-sample"
            trace = root / "xnu-native-e2e-test/first-fault" / run
            trace.mkdir(parents=True)
            (root / ("yudi-" + run)).mkdir()
            (trace / "baseline.log").write_text("session=/captures/sample-boot\n")
            FRAMES["validate_export"](root, run, "sample-boot")
            with self.assertRaisesRegex(ValueError, "Session mismatch"):
                FRAMES["validate_export"](root, run, "another-boot")
            (root / "yudi-combo-ring-older").mkdir()
            with self.assertRaisesRegex(ValueError, "one matching run"):
                FRAMES["validate_export"](root, run, "sample-boot")

    def test_repeats_gaps_and_half_open_interval(self):
        second = FRAMES["NS"]
        rows = [(i * second, s, s != 4) for i, s in enumerate([1, 2, 2, 4, 5])]
        result = FRAMES["interval"](rows, second, 4 * second)
        self.assertEqual((result["unique"], result["duplicates"], result["missing"]), (2, 1, 1))
        self.assertEqual(result["bad_copy"], 1)
        self.assertEqual(result["maximum"], 2000)
        self.assertAlmostEqual(result["fps"], 2 / 3, places=4)
