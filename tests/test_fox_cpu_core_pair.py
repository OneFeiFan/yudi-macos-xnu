# SPDX-License-Identifier: MIT
"""Run paired IRQ observation only against synthetic procfs and the original session fixtures."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASE = runpy.run_path(str(ROOT/'tests/test_fox_cpu.py'))
PAIR = runpy.run_path(str(ROOT/'tools/boot-menu/cpu-core/pair.py'))['compose']()
put = BASE['put']


def interrupts(step):
    def row(n,kind,delta):
        counts = ' '.join(str(1000+step*(delta+i)) for i in range(8))
        return f'{n}: {counts} {kind}'
    return '\n'.join([' '.join(f'CPU{i}' for i in range(8)),
                      row(' 36','GICv3 30 Level arch_timer',5),
                      row(' 53','GICv3 54 Level avoid-printing-me',0),
                      row('IPI0','Rescheduling interrupts',1),
                      row('IPI1','Function call interrupts',2),
                      row('IPI2','CPU stop interrupts',0),
                      ' Err: 0'])


class CPUCorePair(unittest.TestCase):
    def setUp(self):
        out = ROOT/'out/rec-cpu-core/pair'
        out.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=out)
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.one,self.two = self.home/'a',self.home/'b'

    def layout(self,first):
        for step,root in enumerate((self.one,self.two)):
            BASE['tree'](root,step,first)
            put(root,'proc/interrupts',interrupts(step))
            put(root,'proc/pressure/cpu',f'some avg10=0.00 avg60=0.50 avg300=0.20 total={420+13*step}')

    def result(self,ok=True,bb=False,script=PAIR):
        env = os.environ.copy()
        shell = ['sh']
        if bb:
            binary = shutil.which('busybox')
            if not binary:
                self.skipTest('BusyBox unavailable')
            tools = self.home/'bin'
            tools.mkdir(exist_ok=True)
            # No sleep, external monitoring tool or system property service.
            for app in ('awk','cat','tr','grep','readlink','dd'):
                if not (tools/app).exists():
                    (tools/app).symlink_to(binary)
            env['PATH'] = str(tools)
            shell = [binary,'sh']
        r = sp.run(shell+['-s','--','--fixture',self.one,self.two],input=script,
                   text=True,capture_output=True,env=env,timeout=8)
        self.assertEqual(r.returncode,0 if ok else 2,r.stdout+r.stderr)
        self.assertNotIn('avoid-printing-me',r.stdout)
        self.assertNotIn('12345678-abcd',r.stdout)
        if not ok:
            self.assertNotIn('REC_CPU_IRQ ',r.stdout)
            self.assertNotIn('state=paired',r.stdout)
        return r.stdout+r.stderr

    def test_four_zero_is_not_missing(self):
        self.layout(4)
        text = self.result()
        self.assertIn('binding=4,5,6,7',text)
        self.assertIn('overlap=no',text)
        self.assertIn('interval_ms=1000 delay_s=0 observer_excess_ms=NA cpu_some_us=13 irq_errors=0',text)
        self.assertIn('cpu=0 other_numbered=0 arch_timer=5 ipi=3 resched=1 calls=2',text)
        self.assertEqual(text.count('REC_CPU_IRQ '),8)

    def test_eight_no_schedstats(self):
        self.layout(0)
        put(self.two,'proc/sys/kernel/sched_schedstats',0)
        for busy in (False,True):
            text = self.result(bb=busy)
            self.assertIn('binding=0,1,2,3,4,5,6,7',text)
            self.assertIn('progressed=8',text)
            self.assertNotIn('wait_ns=1200',text)
            self.assertIn('cpu=7 other_numbered=7 arch_timer=12 ipi=24 resched=8 calls=9',text)

    def test_optional_pressure(self):
        self.layout(0)
        (self.two/'proc/pressure/cpu').unlink()
        for busy in (False,True):
            self.assertIn('cpu_some_us=NA',self.result(bb=busy))

    def test_incomplete_reset_or_changed_rows(self):
        self.layout(4)
        for bad in ['',interrupts(1).replace('CPU3','CPU8'),interrupts(1).replace(' 53:', ' 54:'),
                    interrupts(1).replace('1005','999'),interrupts(1).replace(' Err: 0','')]:
            put(self.two,'proc/interrupts',bad)
            self.assertIn('state=incomplete',self.result(False))
        (self.two/'proc/interrupts').unlink()
        self.assertIn('state=incomplete',self.result(False,bb=True))

    def test_new_boot(self):
        self.layout(0)
        # Complete but different boot identity, same PIDs and same counts.
        other = '87654321-1111-2222-3333-111111111111'
        put(self.two,'proc/sys/kernel/random/boot_id',other)
        base = self.two/BASE['BASE']
        put(self.two,BASE['BASE']+'.boot-id',other)
        for p in list(base.parent.iterdir()):
            p.rename(p.with_name(p.name.replace(BASE['BOOT'],other)))
        self.assertIn('reason=session-or-clock',self.result(False))

    def test_only_the_original_sleep(self):
        self.layout(0)
        self.assertEqual(PAIR.count('sleep "$delay"'),1)
        self.assertEqual(PAIR.count('$(sample '),2)
        self.assertNotIn('while true',PAIR)
        # Exercise the real timing equation without sleeping. Keep the synthetic clock.
        script = PAIR.replace('delay=0 ;;','delay=1 ;;').replace('sleep "$delay"',':')
        put(self.two,'proc/uptime','21.08 120.5')
        self.assertIn('delay_s=1 observer_excess_ms=30',self.result(script=script))


if __name__=='__main__':
    unittest.main()
