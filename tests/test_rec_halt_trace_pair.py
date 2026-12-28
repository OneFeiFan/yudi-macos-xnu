#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only local acceptance of the opt-in halt pair. No running devices."""
from pathlib import Path
import json
import runpy
import sys
import unittest

ROOT=Path(__file__).resolve().parents[1]
# Only local kit acceptance uses the generated installer and paired KC.
# Keep direct invocations strict even if their inputs are missing.
if __name__ != '__main__' and not (ROOT/'out/rec-accept-1228/installer/kernel/scripts/fileset_kc.py').is_file():
    raise unittest.SkipTest('requires the local paired kernel installer and device fixture')
API=runpy.run_path(str(ROOT/'tools/boot-menu/cpu-core/halt/trace/pair.py'))
OUT=API['OUT']
PAIR=(Path(sys.argv.pop(1)).absolute() if len(sys.argv)>1 and not sys.argv[1].startswith('-')
      else OUT/'paired')
K27=PAIR/'kernel-k27.macho'
KC=PAIR/'kc.bin'


class PairTest(unittest.TestCase):
    def test_cross_pair_rejected(self):
        with self.assertRaisesRegex(ValueError,'wrong input'):
            API['check_code'](K27,API['PRIOR']['GUEST'])
        with self.assertRaisesRegex(ValueError,'wrong input'):
            API['check_code'](API['CTRL'],KC)

    def test_no_existing_or_external_target(self):
        for item in (PAIR,API['CTRL'],OUT/'probe',OUT.parent/'outside'):
            with self.assertRaisesRegex(ValueError,'fresh direct child'):
                API['output_allowed'](item)

    def test_trace_on_original_stack(self):
        pair=json.loads((PAIR/'pair.json').read_text())
        self.assertFalse(pair['deployed'])
        self.assertFalse(pair['ast_recheck'])
        self.assertEqual(pair['trace'],API['K']['THREE'])
        self.assertEqual(pair['baseline_kc'],API['PRIOR']['HEAD'])
        self.assertEqual(pair['baseline_kernel'],API['K']['ACTIVE'])
        self.assertEqual(pair['checks']['hosted']['kc_sha256'],API['KC'])
        self.assertEqual(pair['kernel'],API['IMAGE'])
        self.assertEqual(pair['drivers']['XnuEthernet'],
                         json.loads(API['G']['DRV'].read_text())['objects'])
        self.assertEqual(len(pair['drivers']),8)
        self.assertEqual(API['check_code'](K27,KC),pair['calls'])
        self.assertEqual(pair['calls']['_ast_taken_user'],[10])
        self.assertEqual(len(pair['calls']['_vfs_unmountall']),2)


if __name__=='__main__':
    unittest.main()
