#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replay the generated REC check and compare its answers to the sealed budget."""
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODULE = runpy.run_path(str(ROOT/'tools/boot-menu/ram-profile/profile.py'))
SCRIPT = MODULE['generate']()
BUDGET, GUARD, _ = MODULE['inputs']()
SH = ['sh']
if shutil.which('busybox'):
    SH = ['busybox', 'sh']


class Profile(unittest.TestCase):
    def setUp(self):
        out = ROOT/'out/rec-ram-profile-1228'
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
        fixture = TemporaryDirectory(dir=out)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.vm = self.root/'proc/sys/vm'
        self.fki = self.root/'sys/module/fki/parameters'
        self.vm.mkdir(parents=True)
        self.fki.mkdir(parents=True)
        for key, value in zip(('workingset_protection','clean_min_ratio','clean_low_ratio','anon_min_ratio'),
                              (1, 15, 0, 15)):
            (self.vm/key).write_text(f'{value}\n')
        for name in ('carve_mb','reserve_mb','mapped_carve_size'):
            (self.fki/name).write_text('0\n')
        (self.root/'proc/cmdline').write_text('console=tty0\n')
        (self.root/'proc/stat').write_text(''.join(f'cpu{c} 0\n' for c in range(8)))

    def invoke(self, free, code, *, total=15881196, cma=0, swap=0, extra='', device='yudi',
               compare=False):
        (self.root/'proc/meminfo').write_text(
            f'MemTotal: {total} kB\nMemFree: {free} kB\nMemAvailable: {total} kB\n'
            f'CmaFree: {cma} kB\nSwapTotal: {swap} kB\n'+extra)
        def run(body):
            script = body.replace('/proc', str(self.root/'proc')).replace('/sys/module/fki', str(self.fki.parent))
            return subprocess.run(SH, input=script, capture_output=True, text=True, timeout=5)
        before = {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        props = '''getprop() {
case "$1" in init.svc.recovery) echo running;; ro.product.device) echo DEVICE;;
twrp.user.0.decrypt) echo 1;; *) return 1;; esac
}
'''.replace('DEVICE',device)
        result = run(props+SCRIPT)
        self.assertEqual(result.returncode, code, result)
        self.assertEqual(before, {p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        self.assertTrue(any('\u4e00' <= ch <= '\u9fff' for ch in result.stderr))
        line, = result.stdout.splitlines()
        self.assertTrue(line.startswith('YUDI_REC_RAM_V1 '))
        fields = dict(pair.split('=') for pair in line.split()[1:])
        self.assertEqual(int(fields['code']), code)
        self.assertEqual(fields['launcher'], MODULE['LAUNCHER'][:8])
        if code:
            self.assertNotIn('target_mib',fields)
        else:
            self.assertGreaterEqual(int(fields['guard_mib']),4096)
            self.assertEqual(int(fields['short_kib']),0)
        if compare:
            probe = run('set -eu\nfail(){ exit 1; }\n'+BUDGET+
                        '\nset -- desktop\nyudi_fki_budget "$1" /proc /sys/module/fki/parameters\n'+GUARD)
            self.assertEqual(probe.returncode==0,code==0,probe)
            if code==0:
                self.assertIn('target_mb='+fields['target_mib']+'\n',probe.stdout)
                self.assertIn('ram_mb='+fields['ram_mb']+'\n',probe.stdout)
                self.assertIn('host_guard_mb='+fields['guard_mib']+' target_mb=',probe.stdout)
        parsed = MODULE['parse_reply'](result.stdout.encode(),code)
        self.assertEqual(parsed['reason'],fields['reason'])
        return fields

    def test_production_sample_and_warm_vm(self):
        first = self.invoke(13093656,0,cma=677152,compare=True)
        self.assertEqual((first['target_mib'],first['ram_mb']),('8192','8128'))
        (self.vm/'clean_min_ratio').write_text('0\n')
        self.assertEqual(self.invoke(14400*1024,0,compare=True)['target_mib'],'9216')

    def test_8g_is_not_a_supported_sku(self):
        self.invoke(5300*1024,20,total=7490*1024,compare=True)
        self.invoke(7679*1024,20,total=7680*1024-1,compare=True)
        # Even an artificially high MemFree would pass the old budget here.
        self.invoke(7800*1024,24,total=7900*1024)

    def test_12g_and_fki_exact_cutoffs(self):
        for cma,minimum in [(0,7680),(1024*1024,7680),(1024*1024+1,7681),(1536*1024,8192)]:
            with self.subTest(cma=cma):
                low=self.invoke(minimum*1024-1,21,total=11520*1024,cma=cma,compare=True)
                self.assertEqual(low['short_kib'],'1')
                ok=self.invoke(minimum*1024,0,total=11520*1024,cma=cma,compare=True)
                self.assertEqual((ok['target_mib'],ok['ram_mb']),('3328','3264'))
        self.assertEqual(self.invoke(9000*1024,0,total=11520*1024,compare=True)['target_mib'],'4608')

    def test_refuse_ambiguous_data(self):
        self.invoke(11000000,23,cma='00')
        self.invoke(11000000,23,extra='CmaFree: 0 kB\n')
        self.invoke(11000000,23,extra='MemFree: 0 kB\n')
        self.invoke(11000000,22,cma=12000000)
        self.invoke(11000000,22,device='different')
        (self.fki/'reserve_mb').write_text('128\n')
        self.invoke(11000000,22)
        (self.fki/'reserve_mb').write_text('0\n')
        (self.root/'proc/stat').write_text('cpu0 0\n')
        self.invoke(11000000,22)

    def test_reject_missing_stale_and_partial_receipts(self):
        parse = MODULE['parse_reply']
        ok = ('YUDI_REC_RAM_V1 code=0 reason=budget launcher=e7f4e3b6 total_kib=15881196 '
              'free_kib=13093656 cma_kib=677152 guard_mib=4096 required_kib=7864320 '
              'short_kib=0 target_mib=8192 ram_mb=8128 clean_min=15')
        self.assertEqual(parse(ok+'\r\n',0)['target_mib'],8192)
        for bad in ('',ok+'\n'+ok,ok+' code=0',ok.replace('e7f4e3b6','ecafab15'),
                    ok.replace('ram_mb=8128','ram_mb=8192'),ok.replace('4096','0'),
                    ok.replace('clean_min=15',''),ok.replace('13093656','5000000')):
            with self.assertRaises(ValueError):
                parse(bad,0)
        with self.assertRaises(ValueError):
            parse(ok,1)

    def test_unknown_reclaim_and_swap(self):
        self.invoke(11000000,23,swap=1024)
        for name in ('clean_min_ratio','anon_min_ratio','clean_low_ratio','workingset_protection'):
            path = self.vm/name
            previous = path.read_text()
            path.write_text('7\n')
            self.invoke(11000000,23)
            path.write_text(previous)

if __name__ == '__main__':
    unittest.main()
