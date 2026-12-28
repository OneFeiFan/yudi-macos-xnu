#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the actual guard in the shell, optionally including the two private kits."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
PKG = runpy.run_path(str(ROOT/'tools/boot-menu/joint-day/guard.py'))
GUARD = PKG['GUARD'].replace(
    '{boot // (UNIT * M) * UNIT}', '64').replace('{boot}', '94846976')
BUDGET = (ROOT/'tools/device-launch/fki-budget.sh').read_text()
FINAL = 'set -- "ram_mb=$ram" "ram_min_mb=$ram_min" "host_guard_mb=$host_guard"'


def invoke(free, cma=0, total=15881196, mode='desktop', guard=GUARD, budget=BUDGET):
    with TemporaryDirectory() as tmp:
        p = Path(tmp)
        for name in ('carve_mb', 'reserve_mb', 'mapped_carve_size'):
            (p/name).write_text('0\n')
        (p/'cmdline').write_text('console=tty0\n')
        (p/'stat').write_text(''.join('cpu%d 0\n' % n for n in range(8)))
        (p/'meminfo').write_text(f'MemTotal: {total} kB\nMemFree: {free} kB\n'
                                 f'MemAvailable: {total} kB\nCmaFree: {cma} kB\n')
        script = ('set -eu\nfail() { echo "$*" >&2; exit 1; }\n'+budget+
                  '\nyudi_fki_budget "$1" "$2" "$2" || fail budget\n'+
                  guard.replace('/proc/meminfo', '"$2/meminfo"')+FINAL+'\necho "$@"\n')
        return subprocess.run(['sh', '-c', script, 'rec', mode, tmp],
                              text=True, capture_output=True)


class Budget(unittest.TestCase):
    def test_replayed_free_pages(self):
        for free, expected in ((13085852, 8192), (13852408, 8960), (14400*1024, 9216)):
            with self.subTest(free=free):
                r = invoke(free)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(f'target_mb={expected}\n', r.stdout)
                self.assertEqual(r.stdout.splitlines()[-1],
                                 f'ram_mb={expected-64} ram_min_mb=3072 host_guard_mb=4096')

    def test_cma_and_pressure(self):
        for free, total, cma, mb in ((8700, 11500, 0, 4096), (13500, 15500, 1536, 8448),
                                     (7680, 7900, 0, 3328)):
            r = invoke(free*1024, cma*1024, total*1024)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn(f'target_mb={mb}\n', r.stdout)
            self.assertIn(f'host_guard_mb={max(4096, cma+3072)}\n', r.stdout)
        for free in (5700, 7679):
            self.assertNotEqual(invoke(free*1024, total=7900*1024).returncode, 0)
        self.assertNotEqual(invoke(13085852, cma='invalid').returncode, 0)

    def test_other_modes_unchanged(self):
        for mode in ('install', 'restore'):
            self.assertEqual(invoke(13085852, mode=mode).stdout,
                             invoke(13085852, mode=mode, guard='').stdout)


def paired(base, target):
    project = runpy.run_path(str(ROOT/'tests/test_rec_joint_day.py'))
    record = json.loads((target/'build.json').read_text())
    assert record['schema'] == 'joint-guard-v1' and record['paired'] and not record['deployed']
    assert record['boot'] == PKG['PKG']['BOOT']
    assert record['recovery'] == PKG['REC'] == PKG['sha'](target/'image/recovery.img')
    old, a = project['archive'](base)
    new, b = project['archive'](target)
    delta = {k for k in old if old[k] != new.get(k)}
    print('runtime changes', sorted(delta), flush=True)
    assert old.keys() == new.keys() and all(old[k][0] == new[k][0] for k in old)
    assert old['start.sh'][1] == PKG['BEFORE'] and new['start.sh'][1] == record['launcher']
    assert delta == {'boot-probe.sh', 'sha256.installed', 'start.sh'}
    assert new['firmware/kc.bin'][1] == record['kc'] == PKG['CACHE']['KC']
    before, after = (t['boot-probe.sh'].decode() for t in (a,b))
    start = before.index('if [ "$1" = desktop ]; then\n    rec_goal=')
    assert before[:start]+GUARD+before[before.index(FINAL):] == after
    budget = after[after.index('yudi_fki_host()'):after.index('yudi_fki_budget "$1"')]
    assert 'ram_mb=8128 ram_min_mb=3072 host_guard_mb=4096' in invoke(13085852, budget=budget).stdout
    print('verified exact probe and final FKI parameters', flush=True)
    with TemporaryDirectory(dir=target.parent) as temp:
        project['SESSION']['simulate'](Path(temp), target)


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--pair' and __debug__:
        paired(*(Path(k).resolve(strict=True) for k in sys.argv[2:]))
    else:
        unittest.main()
