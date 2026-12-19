"""Run the installer copy/reinstall paths on a bundle produced under umask 077."""
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest


INSTALL = Path(__file__).resolve().parents[1] / "tools/guest-install.sh.in"
MAIN = "Contents/MacOS/XnuCpuMetal"
RUNTIME = "Contents/Frameworks/libxnu_m2v.dylib"


def private_bundle(path, content, direct=False):
    for file in [MAIN, "Contents/Info.plist"] + ([] if direct else [RUNTIME]):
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
mh=$2
XNU_MAIN_SHA256=$1
M2V_SHA256=$2
"""
        for direct, previous, prior in [
            (False, False, None), (False, False, b"old"), (False, False, b"current"),
            (True, False, None), (True, True, b"old"), (True, True, b"current"),
            (True, False, b"current"), (False, True, b"current"),
        ]:
            with self.subTest(prior=prior, direct=direct, previous=previous), tempfile.TemporaryDirectory() as tmp:
                dest = Path(tmp) / "GPUBundles/XnuCpuMetal.bundle"
                if prior is not None:
                    private_bundle(dest, prior, previous)
                private_bundle(Path(tmp) / "stage/XnuCpuMetal.bundle", b"current", direct)
                digest = hashlib.sha256(b"current").hexdigest()
                run = subprocess.run(["sh", "-s", digest, "" if direct else digest], cwd=tmp, input=harness + script,
                                     text=True, capture_output=True, timeout=10)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                current = prior == b"current" and previous == direct
                self.assertEqual("already-current" in run.stdout, current)
                backup = dest.parent / ".backup"
                self.assertEqual(backup.exists(), prior is not None and not current)
                if backup.exists():
                    self.assertEqual((backup / MAIN).read_bytes(), prior)
                    self.assertEqual((backup / RUNTIME).exists(), not previous)
                self.assertEqual((dest / RUNTIME).exists(), not direct)
                self.assertEqual((dest / MAIN).read_bytes(), b"current")
                for file in [dest, *dest.rglob("*")]:
                    expected = 0o644 if file.name == "Info.plist" else 0o755
                    self.assertEqual(file.stat().st_mode & 0o777, expected, file)
