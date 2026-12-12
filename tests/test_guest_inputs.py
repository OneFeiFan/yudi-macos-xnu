"""No network, Apple data, guest runtime or device is needed for these tests."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools/installer'))
import guest_pair as pair
import yudi


class GuestInputs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.guest = self.root/'guest/release'
        self.guest.mkdir(parents=True)

    def response(self, block, status=206):
        r = Mock(status=status, headers={'Content-Range': f'bytes 3-{2+len(block)}/{pair.TOTAL}'})
        r.geturl.return_value = pair.URL
        r.read.return_value = block
        r.__enter__ = Mock(return_value=r)
        r.__exit__ = Mock(return_value=False)
        return r

    def test_exact_range_digest_and_expansion_limit(self):
        data = b'fixture' * 1000
        compressed = zlib.compress(data)[2:-4]
        good = hashlib.sha384(data).hexdigest()
        with patch.object(pair, 'urlopen', return_value=self.response(compressed)):
            self.assertEqual(pair.apple_member(3, len(compressed), len(data), good), data)
            with self.assertRaisesRegex(ValueError, 'digest'):
                pair.apple_member(3, len(compressed), len(data), 'f'*96)
            with self.assertRaisesRegex(ValueError, 'Oversized'):
                pair.apple_member(3, len(compressed), 80, good)

    def test_never_reads_full_image_or_wrong_range(self):
        for r in (self.response(b'x', 200), self.response(b'xy')):
            with patch.object(pair, 'urlopen', return_value=r):
                with self.assertRaisesRegex(ValueError, 'Refusing'):
                    pair.apple_member(3, 1, 9, '')
            r.read.assert_not_called()

    def test_offline_rejects_missing_or_changed_base_without_fetch(self):
        with patch.object(pair, 'urlopen', side_effect=AssertionError('network')):
            with self.assertRaisesRegex(ValueError, 'Missing'):
                pair.stock(self.root, True)
            f = self.root/'StaticTrustCache-26B123.bin'
            f.write_bytes(b'unrelated')
            with self.assertRaisesRegex(ValueError, 'Invalid'):
                pair.stock(self.root, False)
            self.assertEqual(f.read_bytes(), b'unrelated')

    def test_only_exact_components_from_pinned_kit(self):
        (self.root/'kernel').mkdir()
        (self.root/'kernel/kernel.json').write_text(json.dumps({'stock_sha256': pair.STOCK_KC}))
        for names in [tuple(pair.ALLOWED) + ('extra',), ('wrong',)*4]:
            doc = dict(guest_code_directories=[dict(path=n) for n in names])
            (self.guest/'MANIFEST.json').write_text(json.dumps(doc))
            with self.assertRaisesRegex(ValueError, 'component set'):
                pair.verify_guest(self.root)

    def test_failed_recipe_is_never_published_and_cache_is_checked(self):
        raw = b'test'
        receipt = self.guest/pair.MANIFEST
        receipt.write_text(json.dumps({'trustcache_sha256': hashlib.sha256(raw).hexdigest()}))

        def generate(kit, base, out):
            (out/pair.CACHE).write_bytes(raw)
            (out/pair.MANIFEST).write_text('wrong')

        with patch.object(pair, 'stock'), patch.object(pair, 'generate', side_effect=generate):
            with self.assertRaisesRegex(ValueError, 'differs'):
                pair.prepare(self.root, self.root, False)
        self.assertFalse(list(self.root.glob('guest-pair-*')))
        dest = self.root/('guest-pair-' + pair.digest(receipt))
        dest.mkdir()
        (dest/pair.MANIFEST).write_bytes(receipt.read_bytes())
        (dest/pair.CACHE).write_bytes(raw)
        with patch.object(pair, 'stock', side_effect=AssertionError('unexpected stock access')):
            self.assertEqual(pair.prepare(self.root, self.root, True), dest)
            (dest/pair.CACHE).write_bytes(b'tampered')
            with self.assertRaisesRegex(ValueError, 'Unexpected cached'):
                pair.prepare(self.root, self.root, True)

    def test_plain_disk_uses_recipe_but_broken_companion_never_falls_back(self):
        args = SimpleNamespace(action='install', disk=self.root/'raw.img', raw_sha256=None, firmware=None,
                               offline=False)
        with patch.object(pair, 'prepare', return_value=self.root) as auto:
            self.assertEqual(yudi.inputs_for(args, self.root), (self.root, None))
            yudi.companion(args.disk).mkdir()
            self.assertEqual(yudi.inputs_for(args, self.root)[0], yudi.companion(args.disk))
            args.firmware = self.root/'missing.zip'
            with self.assertRaisesRegex(ValueError, 'Missing'):
                yudi.inputs_for(args, self.root)
            auto.assert_called_once()


if __name__ == '__main__':
    unittest.main()
