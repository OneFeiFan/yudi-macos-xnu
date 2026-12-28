# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic boot records. No module loading, sysfs or tablet access."""
from pathlib import Path
import runpy
import unittest

CPU = runpy.run_path(str(Path(__file__).resolve().parents[1]/'tools/boot-menu/cpu-core/audit.py'))
plan, observed = CPU['plan'],CPU['observed']


def boot(n=8, first=0):
    rows = ['Booting Linux on physical CPU 0x0000000000']
    rows.extend(f'CPU{i}: Booted secondary processor {i<<8:#x}' for i in range(1,8))
    rows.extend([f'fki: xnu: running on MPIDR Aff1:Aff0 {first<<8:#x}', f'fki: xnu: XNU CPUs {n:#x}'])
    for i in reversed(range(n)):
        rows.append(f'[processor_init] processor {i} belongs to processor set 0 of type 1')
        if i:
            rows.append(f'fki: xnu: XNU CPU starts on Linux CPU {i:#x}')
        mpidr = hex((first+i)<<8) if first+i else '0'
        rows.append(f'XnuCPU: CPU {i} (MPIDR {mpidr}) registered'+(', boot CPU' if not i else ''))
    return '\n'.join(rows)


class CPUCore(unittest.TestCase):
    def test_ready_and_physical_zero(self):
        log = boot()
        cfg = plan(log,8,0)
        self.assertEqual(cfg['slots'],list(range(0,128,16)))
        self.assertEqual(cfg['default_monitor'],7)
        self.assertEqual(cfg['host_only'],[])
        for spelling in ('0','0x0'):
            self.assertEqual(observed(log.replace('(MPIDR 0)',f'(MPIDR {spelling})'),cfg)['secondaries'],7)

    def test_control_and_counterfactual(self):
        for n,first in [(4,4),(7,1)]:
            log = boot(n,first)
            cfg = plan(log,n,first)
            self.assertEqual(cfg['host_only'],list(range(first)))
            self.assertEqual(cfg['default_monitor'],0)
            self.assertEqual(observed(log,cfg)['registered'],n)
            with self.assertRaises(ValueError):
                observed(log,plan(log,8,0))

    def test_refuse_unsafe_or_ambiguous_projection(self):
        log = boot()
        for n,first in ((8,1),(9,0),(8,-1),(0,0)):
            with self.assertRaises(ValueError):
                plan(log,n,first)
        for bad in (log+log,log.replace('CPU7:','CPU6:'),log.replace('CPU1:','?'),
                    log.replace('processor 0x700','processor 0x1000')):
            with self.assertRaises(ValueError):
                plan(bad,8,0)

    def test_partial_or_conflicting_evidence(self):
        log = boot()
        cfg = plan(log,8,0)
        for bad in (log.replace('starts on Linux CPU 0x1','starts on Linux CPU 0x7'),
                    log.replace('(MPIDR 0x100)','(MPIDR 0x700)'),
                    log.replace('processor 3 belongs','processor 5 belongs'),
                    log.replace(', boot CPU',''),log+'\nfki: xnu: secondary CPU parked',
                    log+'\nXnuCPU: CPU 3 (MPIDR 0x300) registration failed',
                    log+'\nKernel boot args: -v cpumask=0x0f'):
            with self.assertRaises(ValueError):
                observed(bad,cfg)


if __name__=='__main__':
    unittest.main()
