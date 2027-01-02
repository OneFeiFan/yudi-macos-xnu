# SPDX-License-Identifier: MIT
"""card.sh on a made-up OrangeFox. With YUDI_DLKM set to the modules of a real
vendor_dlkm, also whether every symbol is there when a module asks for it."""
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1]/'tools/boot-menu/sound/card.sh'
SHELLS = [s for s in ('dash', 'mksh') if shutil.which(s)]
AMPS = [f'{p}{q}{r}' for p in 'TB' for q in 'LR' for r in 'LH']
LIBS = 'libjson.so libqmi_cci.so libqmi_common_so.so libqmi_encdec.so libqmi_csi.so'.split()
WANTED = [w for w in TOOL.read_text().split("MODULES='")[1].split("'")[0].split()]


class Card(unittest.TestCase):
    def fox(self, d, deps=None, already='gpr_dlkm spf_core_dlkm'):
        """deps: module -> what it needs, in the order of modules.dep."""
        root, tools = Path(d)/'root', Path(d)/'bin'
        deps = {**{m: [] for m in WANTED}, 'gpr_dlkm': [], 'spf_core_dlkm': ['gpr_dlkm'], **(deps or {
            'machine_dlkm': ['cs35l43_dlkm', 'wcd938x_dlkm', 'wcd_core_dlkm', 'spf_core_dlkm', 'gpr_dlkm'], 'wcd938x_dlkm': ['wcd_core_dlkm']})}
        for p in ('tmp', 'lib/firmware', 'proc/asound', 'sys/module/firmware_class/parameters', 'sys/class/remoteproc/remoteproc0', 'dev/block/mapper'):
            (root/p).mkdir(parents=True)
        (root/'sys/module/firmware_class/parameters/path').write_text('/lib/firmware\n')
        (root/'sys/class/remoteproc/remoteproc0/name').write_text('3000000.remoteproc-adsp\n')
        (root/'sys/class/remoteproc/remoteproc0/state').write_text('running\n')
        (root/'proc/modules').write_text(''.join(f'{m} 4096 0 - Live 0x0\n' for m in already.split()))
        (root/'proc/asound/cards').write_text('--- no soundcards ---\n')
        for i in range(8):
            a = root/f'sys/bus/i2c/devices/{2 if i < 4 else 5}-004{i % 4}'
            a.mkdir(parents=True)
            (a/'name').write_text('cs35l43\n')
        v, m = root/'dev/block/mapper/vendor_a', root/'dev/block/mapper/vendor_dlkm_a'
        for p in (v/'firmware', v/'lib64', v/'bin', m/'lib/modules'):
            p.mkdir(parents=True)
        for f in ['cs35l43-dsp1-spk-prot.wmfw']+[a+'-cs35l43-dsp1-spk-prot.bin' for a in AMPS]:
            (v/'firmware'/f).write_text(f)
        for f in LIBS:
            (v/'lib64'/f).write_text(f)
        (v/'bin/pd-mapper').write_text('#!/bin/sh\ntouch "$YUDI_CARD_ROOT/mapper"\n')
        for n in deps:
            (m/'lib/modules'/f'{n}.ko').write_text(n)
        (m/'lib/modules/modules.dep').write_text(''.join(f'/vendor/lib/modules/{n}.ko:'+''.join(f' /vendor/lib/modules/{x}.ko' for x in ds)+'\n' for n, ds in deps.items()))
        tools.mkdir()
        scripts = {
            'getprop': 'case "$1" in init.svc.recovery) echo ${FOX-running} ;; ro.boot.slot_suffix) echo _a ;; *) echo 1 ;; esac',
            'unshare': 'shift; exec "$@"',
            'mount': 'for a; do last=$a; done; case "$*" in *rprivate*) exit 0 ;; esac; for a; do [ "$a" = "$last" ] || src=$a; done; cp -r "$src/." "$last/"',
            'umount': 'rm -rf "$1"/*',
            'pidof': '[ -e "$YUDI_CARD_ROOT/mapper" ]', 'dmesg': 'echo "cs35l43 2-0040: probed"', 'sleep': '/bin/sleep 0.05',
            # Like the kernel: refuses one that is there, and the card comes with the last codec.
            'insmod': '''m=$(basename "$1" .ko); r=$YUDI_CARD_ROOT
[ "${REFUSE:-}" != "$m" ] || exit 1
grep -q "^$m " $r/proc/modules && exit 1
echo "$m 4096 0 - Live 0x0" >> $r/proc/modules; echo $m >> $r/order
if [ $m = cs35l43_dlkm ]; then for a in $r/sys/bus/i2c/devices/*; do mkdir $a/driver; done; fi
if [ $m = machine_dlkm ] && [ -z "${NOCARD:-}" ]; then printf ' 0 [waipiomtpsndcar]: waipio-mtp-snd- - waipio-mtp-snd-card\\n                      waipio-mtp-snd-card\\n' > $r/proc/asound/cards; echo '00-31: TDM' > $r/proc/asound/pcm; fi'''}
        for n, body in scripts.items():
            (tools/n).write_text('#!/bin/sh\n'+body+'\n')
            (tools/n).chmod(0o755)
        return root, tools

    def run_it(self, shell, root, tools, *args, **env):
        r = sp.run([shell, TOOL, *args], env={'YUDI_CARD_ROOT': str(root), 'PATH': f'{tools}:/usr/bin:/bin', **env}, capture_output=True, text=True, timeout=60)
        self.assertEqual([p.name for p in (root/'tmp').iterdir() if p.name.startswith('yudi-card.')], [], 'left a mount point')
        return r

    def each(self, check):
        for shell in SHELLS:
            with self.subTest(shell=shell), tempfile.TemporaryDirectory() as d:
                check(shell, *self.fox(d))

    def test_up(self):
        def check(shell, root, tools):
            r = self.run_it(shell, root, tools)
            self.assertEqual(r.returncode, 0, r.stdout+r.stderr)
            self.assertIn('YUDI_CARD_READY card=waipio-mtp-snd- pcm=1 amps=8', r.stdout)
            order = (root/'order').read_text().split()
            self.assertEqual(sorted(order), sorted(WANTED))
            self.assertLess(order.index('wcd_core_dlkm'), order.index('wcd938x_dlkm'))
            self.assertEqual(order[-1], 'machine_dlkm')
            self.assertEqual(len(list((root/'lib/firmware').iterdir())), 9)
            report = (root/'tmp/yudi-card/report.txt').read_text()
            self.assertIn('amps=8 adsp=running mapper=yes', report)
            # Again: nothing is loaded twice.
            r = self.run_it(shell, root, tools)
            self.assertEqual((r.returncode, 'MODULE' in r.stdout), (0, False))
            self.assertEqual(self.run_it(shell, root, tools, 'status').returncode, 0)
        self.each(check)

    def test_refusals(self):
        def check(shell, root, tools):
            for why, env, change in (('only in OrangeFox', {'FOX': 'stopped'}, None), ('module=wcd_core_dlkm refused', {'REFUSE': 'wcd_core_dlkm'}, None),
                                     ('firmware=BRL', {}, root/'dev/block/mapper/vendor_a/firmware/BRL-cs35l43-dsp1-spk-prot.bin'),
                                     ('macOS is running', {}, root/'sys/module/xnu')):
                if change and change.exists():
                    change.unlink()
                elif change:
                    change.mkdir()
                r = self.run_it(shell, root, tools, **env)
                self.assertEqual(r.returncode, 1, why)
                self.assertIn(why, r.stderr)
            self.assertEqual(self.run_it(shell, root, tools, 'play').returncode, 2)
        self.each(check)

    def test_no_card(self):
        def check(shell, root, tools):
            r = self.run_it(shell, root, tools, NOCARD='1')
            self.assertEqual(r.returncode, 1)
            self.assertIn('YUDI_CARD_WAITING card=none pcm=0 amps=8', r.stdout)
        self.each(check)

    def test_plays_nothing(self):
        code = '\n'.join(x for x in TOOL.read_text().splitlines() if not x.startswith('#'))
        for word in ('tinyplay', 'agmplay', 'tinymix', '/dev/snd', 'dd ', 'remount', 'rw,'):
            self.assertNotIn(word, code)

    @unittest.skipUnless(os.environ.get('YUDI_DLKM'), 'set YUDI_DLKM and YUDI_RECOVERY_MODULES for the real ones')
    def test_real_modules(self):
        """YUDI_RECOVERY_MODULES: modules.load.recovery of the stock vendor_boot."""
        dlkm = Path(os.environ['YUDI_DLKM'])
        name = lambda x: x.strip().split('/')[-1].removesuffix('.ko')
        deps = {name(a): [name(x) for x in b.split()] for a, b in (x.split(':') for x in (dlkm/'modules.dep').read_text().splitlines())}
        have = {name(x) for x in Path(os.environ['YUDI_RECOVERY_MODULES']).read_text().splitlines()}
        have |= {'q6_pdr_dlkm', 'q6_notifier_dlkm', 'snd_event_dlkm', 'gpr_dlkm', 'spf_core_dlkm', 'adsp_loader_dlkm'}  # init.recovery.qcom.rc
        with tempfile.TemporaryDirectory() as d:
            root, tools = self.fox(d, deps, ' '.join(x.replace('-', '_') for x in have))
            r = self.run_it('sh', root, tools)
            self.assertEqual(r.returncode, 0, r.stdout+r.stderr)
            order = (root/'order').read_text().split()
        print('\nreal order:', ' '.join(order))
        self.assertLessEqual(set(WANTED), set(order))
        # Beside the list only these two helpers, and nothing of USB or charging.
        self.assertEqual(set(order)-set(WANTED), {'mbhc_dlkm', 'audpkt_ion_dlkm'})
        nm = lambda *a: {x.split()[-1] for x in sp.run(['nm', *a], capture_output=True, text=True).stdout.splitlines() if x.strip()}
        gives = {m: {s[10:] for s in nm('--defined-only', dlkm/f'{m}.ko') if s.startswith('__ksymtab_')} for m in deps if (dlkm/f'{m}.ko').exists()}
        owner = {s: m for m, syms in gives.items() for s in syms}
        ready = {m.replace('-', '_') for m in have}
        for m in order:
            for s in nm('-u', dlkm/f'{m}.ko'):
                if s in owner:
                    self.assertIn(owner[s].replace('-', '_'), ready, f'{m} needs {s} of {owner[s]}')
            ready.add(m)


if __name__ == '__main__':
    unittest.main()
