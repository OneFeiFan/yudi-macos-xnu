#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""REC lease lifecycle and optional byte-level verification of a private release."""
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SNIPPET = (ROOT/'tools/boot-menu/joint-day/reclaim.sh').read_text()


class Lease(unittest.TestCase):
    def case(self, initial='15', mode='running', swap=0, code=':'):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            config = dict(workingset_protection='1', clean_min_ratio=initial,
                          clean_low_ratio='0', anon_min_ratio='15')
            for k,v in config.items():
                (base/k).write_text(v+'\n')
            (base/'meminfo').write_text('SwapTotal: %d kB\n' % swap)
            (base/'sock').touch()
            shell = """set -eu
getprop() {
    case "$1" in
        init.svc.recovery) echo "$mode" ;;
        ro.product.device) echo yudi ;;
        twrp.user.0.decrypt) echo 1 ;;
    esac
}
mode=$1
"""
            body = SNIPPET.replace('/proc/sys/vm', '.').replace('/proc/meminfo','./meminfo')
            body = body.replace('-S /tmp/yudi-recovery-live/display.sock','-f ./sock')
            r = subprocess.run(['sh','-c',shell+body+'\ncat clean_min_ratio\n'+code,'lease',mode],
                               cwd=tmp, capture_output=True, text=True)
            for k,v in config.items():
                if k != 'clean_min_ratio':
                    self.assertEqual((base/k).read_text(), v+'\n')
            return r, (base/'clean_min_ratio').read_text().strip()

    def test_normal_and_exit(self):
        for code in (':','exit 7','kill -TERM $$'):
            r, current = self.case(code=code)
            self.assertEqual((r.stdout.strip(), current), ('0', '15'))
            self.assertIn('action=restore clean_min=15', r.stderr)

    def test_external_change(self):
        r,current = self.case(code='echo 7 > clean_min_ratio')
        self.assertIn('reason=changed',r.stderr)
        self.assertEqual(current,'7')

    def test_outside_profile(self):
        for args in (dict(mode='stopped'),dict(swap=1024),dict(initial='8')):
            r,current = self.case(**args)
            self.assertNotEqual(r.returncode,0)
            self.assertEqual(current,args.get('initial','15'))
        r,current = self.case(initial='0')
        self.assertEqual((r.returncode, current), (0,'0'))
        self.assertNotIn('action=restore',r.stderr)


def check(old, new):
    project = runpy.run_path(str(ROOT/'tests/test_rec_joint_day.py'))
    report = json.loads((new/'build.json').read_text())
    baseline = json.loads((old/'build.json').read_text())
    assert report['schema']=='joint-reclaim-v1' and baseline['schema']=='joint-guard-v1'
    assert report['paired'] and not report['deployed']
    assert all(report[k]==baseline[k] for k in ('boot','recovery','kc','selector'))
    assert project['digest'](new/'image/recovery.img') == report['recovery']
    before, after = (project['archive'](d)[0] for d in (old,new))
    delta = {k for k in before if before[k] != after.get(k)}
    print('runtime changes', sorted(delta), flush=True)
    helper='capture-startup-kernel.sh'
    assert delta=={'start.sh','sha256.installed',helper}
    assert before.keys()==after.keys() and all(before[k][0]==after[k][0] for k in before)
    assert report['launcher']==after['start.sh'][1]
    assert before[helper][1]==project['digest'](old/'installer/device-launch'/helper)
    path=new/'installer/device-launch'/helper
    assert after[helper][1]==project['digest'](path)
    assert path.read_text().count(SNIPPET)==1
    assert path.read_text().replace(SNIPPET,'')==(old/'installer/device-launch'/helper).read_text()
    assert after['firmware/kc.bin'][1]==report['kc']
    print('same guest, RAM, CPU, host GPU, REC, I/O and input', flush=True)
    with TemporaryDirectory(dir=new.parent) as tmp:
        project['SESSION']['simulate'](Path(tmp), new)


if __name__=='__main__':
    if len(sys.argv)==4 and sys.argv[1]=='--pair' and __debug__:
        check(*(Path(x).resolve(strict=True) for x in sys.argv[2:]))
    else:
        unittest.main()
