"""Test the exact AIR decoder shipped in the pinned TurnipMetal patch."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


GPU = Path(__file__).resolve().parents[1] / "tools" / "gpu-native"


class AirEnvelopeTest(unittest.TestCase):
    def test_decoder(self):
        with tempfile.TemporaryDirectory() as work:
            patch = GPU / "turnipmetal" / "local-compiler.patch"
            subprocess.run(["git", "apply", "--include=driver/AirEnvelope.h", patch],
                           cwd=work, check=True)
            subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-Wall",
                            "-Wextra", "-Werror", "-Idriver",
                            GPU / "tests" / "air-envelope.cpp", "-o", "air-test"],
                           cwd=work, check=True)
            subprocess.run(["./air-test"], cwd=work, check=True)


if __name__ == "__main__":
    unittest.main()
