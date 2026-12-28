#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host replay for the diagnostic-only patch. No device or previous logs needed."""
from pathlib import Path
import os
import runpy
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
DIR=ROOT/'tools/boot-menu/cpu-core/halt/trace'
SRC=runpy.run_path(str(DIR/'project.py'))
API=runpy.run_path(str(DIR/'decode.py'))
PFX='[ 1001.500000] fki: xnu] '
START=PFX+API['START']
EXIT=PFX+API['EXIT']+', description none'
PANIC='[ 1001.600000] fki: xnu: XNU panic:'


def decode(lines):
    return API['decode']((line+'\n').encode() for line in lines)


class Trace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch=ROOT/'out/rec-halt-next-1228'
        scratch.mkdir(parents=True,exist_ok=True)
        tmp=tempfile.TemporaryDirectory(dir=scratch)
        cls.addClassCleanup(tmp.cleanup)
        cwd=Path(tmp.name)
        for key in ('hold','start','fail','unmount','exit','take'):
            (cwd/(key+'.inc')).write_text(SRC[key.upper()]+'\n')
        edit=SRC['edits']()['osfmk/arm64/sleh.c'][1]
        (cwd/'vm.inc').write_text(edit[1].removeprefix(edit[0])+'\n')
        exe=cwd/'run'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-O1','-fsanitize=undefined',
                        '-fno-sanitize-recover=all','-I',cwd,Path(__file__).with_suffix('.c'),'-o',exe],
                       env=dict(os.environ,TMPDIR=str(cwd)),check=True)
        cls.stream={}
        for case in range(1,11):
            raw=subprocess.check_output([exe,str(case)],text=True)
            cls.stream[case]=[START]+[PFX+line for line in raw.splitlines()]+([] if case==5 else [EXIT,PANIC])

    def test_distinct_threads_and_memory_error(self):
        report=decode(self.stream[1])
        self.assertEqual(report['state'],'one_same_tid')
        self.assertEqual(report['faults'][0]['vm_fault'],dict(code=10,name='KERN_MEMORY_ERROR'))
        self.assertTrue(report['faults'][0]['apc_entry'])
        self.assertEqual(report['faults'][0]['begin'],'system_unmount_window')
        self.assertEqual(report['hold']['result']['code'],0)
        self.assertFalse(report['same_as_hold_thread'])
        self.assertFalse(report['confirmed_cause'])

    def test_hold_failure_not_fault_code(self):
        r=decode(self.stream[2])
        self.assertEqual(r['hold']['result'],dict(code=5,name='KERN_FAILURE'))
        self.assertEqual(r['faults'][0]['exception_code'],10)

    def test_owner(self):
        self.assertTrue(decode(self.stream[3])['same_as_hold_thread'])

    def test_during_suspend(self):
        r=decode(self.stream[4])
        self.assertEqual(r['hold'],dict(caller_tid=17,result=None))
        self.assertEqual(r['faults'][0]['end'],'hold_call_window')

    def test_unmount_return_is_not_a_successful_halt(self):
        r=decode(self.stream[5])
        self.assertEqual(r['state'],'unmount_returned')
        self.assertFalse(r['confirmed_halt'])
        self.assertEqual(len(self.stream[5]),2)

    def test_early(self):
        r=decode(self.stream[6])
        self.assertIsNone(r['same_as_hold_thread'])
        self.assertIsNone(r['hold']['caller_tid'])

    def test_crossed_window(self):
        f=decode(self.stream[7])['faults'][0]
        self.assertEqual((f['begin'],f['end']),('after_hold','system_unmount_window'))

    def test_indirect_abort(self):
        f=decode(self.stream[8])['faults'][0]
        self.assertIsNone(f['vm_fault'])
        self.assertEqual(f['exception_code'],257)

    def test_unresolved(self):
        for lines in (self.stream[9],self.stream[10],self.stream[1][:1]+self.stream[1][2:]):
            r=decode(lines)
            self.assertEqual(r['state'],'unresolved')
            self.assertIsNone(r['same_as_hold_thread'])

    def test_missing_old_or_mixed_boot(self):
        lines=self.stream[1]
        for bad in (lines[:-1],lines+lines,lines[1:],lines[:2]+lines[3:],[START,EXIT,PANIC],[]):
            with self.assertRaises(ValueError):
                decode(bad)

    def test_reject_contradictions(self):
        for a,b in [('vm=10','vm=0'),('begin=4','begin=5'),('stage=4','stage=1'),
                    ('tid=42','tid=0'),('kr=0','kr=-1'),('reason=1','reason=2'),
                    ('fsc=6','fsc=64'),('apc=1/1','apc=2/1'),('code=10','code=7'),
                    ('xnu] YUDI','darwin console: YUDI')]:
            with self.subTest(changed=a), self.assertRaises(ValueError):
                decode([line.replace(a,b) for line in self.stream[1]])


if __name__=='__main__':
    unittest.main()
