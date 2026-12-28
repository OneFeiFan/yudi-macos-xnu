#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Targeted newc tests. Explicit --sample builds only an unpaired image, never a kit."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import runpy
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
API = runpy.run_path(str(ROOT/'tools/boot-menu/joint-day/image.py'))
A = 'system/bin/yudi-native-display'
B = 'system/bin/yudi-recovery.sh'
C = 'system/bin/yudi-select.sh'
BEFORE = {A: b'alpha', B: b'bravo', C: b'charlie'}
UPDATE = {A: b'a', B: b'bravissimo'}


def hashes(members):
    return {k: sha256(v).hexdigest() for k, v in members.items()}


def entry(name, payload=b'', mode=0o100755):
    raw = name.encode() + b'\0'
    fields = (173, mode, 0, 0, 1, 423, len(payload), 0, 0, 0, 0, len(raw), 0)
    prefix = b'070701' + b''.join(b'%08x' % value for value in fields) + raw
    return prefix + bytes(-len(prefix) % 4) + payload + bytes(-len(payload) % 4)


def pack(members, extra=b''):
    return b''.join(entry('./'+n, v) for n,v in members.items()) + extra + entry('TRAILER!!!')


class JointImage(unittest.TestCase):
    def test_unchanged_payload_and_metadata(self):
        old, new = hashes(BEFORE), hashes(UPDATE)
        output = BytesIO()
        before = pack(BEFORE)
        API['check_members'](BytesIO(before), old)
        proof = API['cpio'](BytesIO(before), output, old, new, UPDATE)
        self.assertEqual(proof['entries'], 4)
        expected = pack(BEFORE | UPDATE)
        self.assertEqual(output.getvalue(), expected + bytes(-len(expected) % 256))
        API['check_members'](output, old | new)
        with self.assertRaises(ValueError):
            API['check_members'](output, old)
        # Reversing the exact delta must recover the original nonpadding bytes.
        undo = {name: BEFORE[name] for name in UPDATE}
        output.seek(0)
        restored = BytesIO()
        self.assertEqual(API['cpio'](output, restored, old | new, hashes(undo), undo), proof)
        self.assertEqual(restored.getvalue(), before + bytes(-len(before) % 256))

    def test_wrong_body_duplicate_missing_member_and_trailing_payload(self):
        for packed in (pack(BEFORE | {A:b'old'}), pack(BEFORE, entry(A, BEFORE[A])),
                       pack({A: BEFORE[A]}), pack(BEFORE) + b'bad'):
            with self.assertRaises(ValueError):
                API['cpio'](BytesIO(packed), BytesIO(), hashes(BEFORE), hashes(UPDATE), UPDATE)
        with self.assertRaises(ValueError):
            API['cpio'](BytesIO(pack(BEFORE)), BytesIO(), hashes(BEFORE), hashes(UPDATE),
                        UPDATE | {B:b'unverified'})

    def test_no_shared_state_across_calls(self):
        # The private target list must not leak from an earlier invocation.
        for key in (A, C):
            payload = {key: b'separate'}
            out = BytesIO()
            API['cpio'](BytesIO(pack(BEFORE)), out, hashes(BEFORE), hashes(payload), payload)
            API['check_members'](out, hashes(BEFORE | payload))

    def test_restrict_delta_and_destination(self):
        old = hashes(BEFORE)
        self.assertEqual(API['delta'](BEFORE | UPDATE, old), hashes(UPDATE))
        for bad in ({}, BEFORE, {A: b''}, {B: 'text'}, {'../'+C: b'x'}, {'/'+C: b'x'},
                    {'init.rc': b'x'}, None):
            with self.assertRaises(ValueError):
                API['delta'](bad, old)
        with self.assertRaisesRegex(ValueError, 'fresh output'):
            API['assemble'](ROOT, ROOT, UPDATE)


def sample():
    folder = ROOT/'out/rec-image-day-1228'
    kit = ROOT/'out/rec-storage-first-image/installer'
    payloads = {A: (ROOT/'out/rec-input-day-1228/build/yudi-native-display').read_bytes(),
                'system/bin/yudi-files/yudi-file-first': (kit/'rec-onboard/yudi-file-first').read_bytes(),
                'system/bin/yudi-files/Yudi-Exchange.zip': (kit/'rec-files/Yudi-Exchange.zip').read_bytes()}
    report = API['assemble'](ROOT/'out/rec-session-safe-1228/candidate/image', folder/'image', payloads)
    with (folder/'report.json').open('x') as stream:
        json.dump(report, stream, indent=2, sort_keys=True)
        stream.write('\n')
    if report['recovery'] != 'fd9dbf019f9d691951b40300235466370e4226e9bde9f2a796bf7a1dda3328f5':
        raise ValueError('not the pinned sample')
    print('verified unpaired image', report['recovery'])


if __name__ == '__main__':
    if sys.argv[1:] == ['--sample']:
        sample()
    else:
        unittest.main()
