"""Run the installer copy/reinstall paths on a bundle produced under umask 077."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest


INSTALL = Path(__file__).resolve().parents[1] / "tools/guest-install.sh.in"
MAIN = "Contents/MacOS/XnuCpuMetal"
RUNTIME = "Contents/Frameworks/libxnu_m2v.dylib"


def private_bundle(path, content):
    for file in [MAIN, RUNTIME, "Contents/Info.plist"]:
        (path / file).parent.mkdir(parents=True, exist_ok=True)
        (path / file).write_bytes(content)
    for entry in [path, *path.rglob("*")]:
        entry.chmod(0o600 if entry.name == "Info.plist" else 0o700)


class GuestPermissions(unittest.TestCase):
    def test_install_modes(self):
        # Simulate macOS-only tools and ownership without root. Use the actual
        # installer transaction, comparison and chmod in a temporary tree.
        script = INSTALL.read_text()
        script = script[script.index('set_bundle_permissions() {'):]
        script = script.replace('/usr/bin/ditto', 'cp -pR')
        for tool in ['/usr/sbin/chown', '/usr/bin/codesign', '/bin/sync']:
            script = script.replace(tool, 'true')
        harness = """set -eu
D=./GPUBundles
ACTIVE=$D/XnuCpuMetal.bundle
BACKUP_TAG=fixture
BK=$D/.backup
STAGE=./stage
P=$STAGE/XnuCpuMetal.bundle
xh=$1
mh=$1
XNU_MAIN_SHA256=$1
M2V_SHA256=$1
"""
        for prior in [None, b"old", b"current"]:
            with self.subTest(prior=prior), tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "GPUBundles/XnuCpuMetal.bundle"
                if prior is not None:
                    private_bundle(dest, prior)
                private_bundle(Path(tmp) / "stage/XnuCpuMetal.bundle", b"current")
                digest = hashlib.sha256(b"current").hexdigest()
                run = subprocess.run(["sh", "-s", digest], cwd=tmp, input=harness + script,
                                     text=True, capture_output=True, timeout=10)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertEqual("already-current" in run.stdout, prior == b"current")
                self.assertEqual((dest.parent / ".backup").exists(), prior == b"old")
                self.assertEqual((dest / MAIN).read_bytes(), b"current")
                for file in [dest, *dest.rglob("*")]:
                    expected = 0o644 if file.name == "Info.plist" else 0o755
                    self.assertEqual(file.stat().st_mode & 0o777, expected, file)
