"""Portable installer checks. No device, credentials or network required."""
import hashlib
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'tools' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class InstallerInputs(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)

    def test_existing_kc_is_never_overwritten_or_downloaded(self):
        helper = script('get-stock-kc')
        target = self.root / 'sample'
        target.write_bytes(b'local input')
        original = target.read_bytes()
        with patch.object(helper, 'fetch', side_effect=AssertionError('unexpected download')), \
                patch('sys.argv', ['get-stock-kc', '--fetch', str(target)]):
            with self.assertRaisesRegex(ValueError, 'SHA-256'):
                helper.main()
            with patch.object(helper, 'STOCK_SHA', hashlib.sha256(original).hexdigest()):
                helper.main()
        self.assertEqual(original, target.read_bytes())

    def test_candidate_check_never_starts_the_launcher(self):
        kit = script('prepare-kit')
        components = self.root / 'components'
        components.mkdir()
        with zipfile.ZipFile(components / 'yudi-macos-magisk.zip', 'w') as package:
            package.write(ROOT / 'magisk/launch.sh', 'launch.sh')
        start = self.root / 'start.sh'
        start.write_text('#!/bin/sh\nexit 85\n')
        start.chmod(0o700)
        revision = 'kit-0123456789abcdef'
        sha = hashlib.sha256(start.read_bytes()).hexdigest()
        config = f'revision={revision}\nlauncher_sha256={sha}\n'
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            kit.verify_selection(self.root, self.root, Path(tmp), revision, config)
        with tempfile.TemporaryDirectory(dir=self.root) as tmp:
            with self.assertRaises(subprocess.CalledProcessError):
                kit.verify_selection(self.root, self.root, Path(tmp), revision, config.replace(sha, '0'*64))
        self.assertFalse((self.root / 'active.conf').exists())


if __name__ == '__main__':
    unittest.main()
