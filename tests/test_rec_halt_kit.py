#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline halt kit tests. Project Android-only paths into an isolated local test directory."""
from copy import deepcopy
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
# Only local kit acceptance uses the generated installer and paired KC.
# Keep direct invocations strict even if their inputs are missing.
if __name__ != '__main__' and not (ROOT/'out/rec-accept-1228/installer/kernel/scripts/fileset_kc.py').is_file():
    raise unittest.SkipTest('requires the local paired kernel installer and device fixture')
API=runpy.run_path(str(ROOT/'tools/boot-menu/cpu-core/halt/kit/runtime.py'))
OUT,OLD,NEW,SRC=(API[k] for k in ('OUT','OLD_START','TARGET','SOURCE'))
PKG=OUT/'candidate/prepared'
BLOB=PKG/('kit-'+NEW[:16]+'.tar.gz')
RAM=API['RAM']/'kit/device/xiaomi/yudi/recovery/root/system/bin'
REC=API['INSTALL']/'rec/tools/boot-menu'
PREP=runpy.run_path(str(REC/'rec-local.py'))
OLD_SEL=API['config'](OLD)
NEW_SEL=API['config'](NEW)


def simulate(directory):
    # Only read pinned artifacts. Materialize regular files under this test root.
    # Android's uid, runtime and module paths are mapped into our unprivileged sandbox.
    root=directory/'run'
    root.mkdir(mode=0o700)
    for launcher,archive in [(OLD,SRC),(NEW,BLOB)]:
        folder=root/'releases'/('kit-'+launcher[:16])
        folder.mkdir(parents=True,mode=0o700)
        with tarfile.open(archive,'r|gz') as tf:
            for name,member in API['members'](tf):
                if member.isdir():
                    continue
                f=folder/name
                f.parent.mkdir(parents=True,exist_ok=True)
                with tf.extractfile(member) as stream,f.open('xb') as out:
                    shutil.copyfileobj(stream,out)
                f.chmod(member.mode)
        API['pin'](folder/'start.sh',launcher)
    (root/'active.conf').write_text(OLD_SEL)
    (root/'active.conf').chmod(0o600)
    driver=directory/'selector-test.sh'
    code=(PKG/'select-kit.sh').read_text()
    for src,dest in [
        ('/data/adb/yudi-macos',root),('/data/adb/modules/yudi.macos.launcher/launch.sh',directory/'absent'),
        ('/system/bin/yudi-launch.sh',RAM/'yudi-launch.sh'),('/sys/module/',str(directory)+'/fake-modules/'),
        ('/tmp/yudi-recovery-live',directory/'live'),
        ('"$(id -u)" = 0','"$(id -u)" = '+str(os.getuid())),
        ('0:0:700',f'{os.getuid()}:{os.getgid()}:700'),('0:0:600:1',f'{os.getuid()}:{os.getgid()}:600:1')]:
        if src not in code:
            raise ValueError('missing expected simulation point')
        code=code.replace(src,str(dest))
    # The real start.sh --check runs its own 80 member SHA checks. No guest code runs.
    # Only model the Android-only preflight in check_recovery. Never invoke --start.
    driver.write_text('''getprop() {
    case "$1" in
        init.svc.recovery) echo running;;
        twrp.user.0.decrypt) echo 1;;
        ro.product.device) echo yudi;;
        *) return 2;;
    esac
}
sh() {
    [ "$2" = --check ] || return 3
    case "$1" in
        "$r"/releases/*/start.sh)
            command sh "$1" --check || return 4
            if [ "${3:-}" = recovery ]; then
                test ! -e "$(dirname "$1")/test-host-busy" || return 5
                echo 'YUDI_RECOVERY_READY=1'
            fi ;;
        "$check") command sh "$@" ;;
        *) return 6 ;;
    esac
}
'''+code)
    return root,driver


class Runtime(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        API['pin'](SRC,API['OLD_SHA'])
        API['pin'](BLOB,API['BUNDLE'])
        for script in ('stage-kit.sh','select-kit.sh'):
            API['pin'](PKG/script,API['digest'](API['OLD']/script))
        API['pin'](RAM/'yudi-launch.sh','5da0645e34b7f273fb4b34cce36418c0f6794ef7dc11243d56cace02e3e4475e')
        cls.control=API['read'](SRC)
        cls.candidate=API['read'](BLOB)

    def test_01_exact_delta(self):
        rec=API['validate'](self.control,self.candidate)
        self.assertEqual(rec['desktop'],[8,0])
        self.assertEqual(rec['checked'],80)
        self.assertEqual(rec['launcher'],NEW)
        self.assertEqual(self.candidate[0]['REC-INPUT.sha256'],self.control[0]['REC-INPUT.sha256'])
        self.assertNotIn('switch',json.loads(self.candidate[0]['REC-INPUT.json']))
        self.assertEqual(rec,json.loads((PKG.parent/'runtime.json').read_bytes())['load'])

    def test_02_reject_mixed_inputs(self):
        for key in ('firmware/kc.bin','boot-probe.sh','REC-INPUT.json','start.sh','sha256.installed',
                    'modules/xnu.ko','firmware/trustcache.bin','WORK-DISK','guest/yudi-payload.img'):
            with self.subTest(key=key),self.assertRaises(ValueError):
                damaged=deepcopy(self.candidate)
                damaged[1][key]=self.control[1][key] if key in API['CHANGES'] else '0'*64
                API['validate'](self.control,damaged)
        damaged=deepcopy(self.candidate)
        damaged[2]['start.sh']=(b'0',0o755,0,0)
        with self.assertRaises(ValueError):
            API['validate'](self.control,damaged)

    def test_03_no_automatic_switch_approval(self):
        release=runpy.run_path(str(REC/'wifi/switch/menu/release.py'))
        data,hashes,_=self.candidate
        ram={p:h for h,p in (l.split('  /') for l in data['REC-INPUT.sha256'].decode().splitlines())}
        info=json.loads(data['REC-INPUT.json'])
        self.assertTrue(release['armed'](ram))
        self.assertFalse(info['halt_trace']['ordered_wifi'])
        for replay in (False,True):
            if replay:
                info['switch']=json.loads(self.control[0]['REC-INPUT.json'])['switch']
            with self.assertRaises(ValueError):
                release['binding'](info,hashes,ram)

    def test_04_selector_model(self):
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            here=Path(tmp)
            root,script=simulate(here)
            prior=root/'releases'/('kit-'+OLD[:16])
            nextkit=root/'releases'/('kit-'+NEW[:16])
            active=root/'active.conf'
            fallback=root/('selection-kit-'+NEW[:16])/'before.conf'
            def choose(action,expected,ok):
                proc=subprocess.run(['sh',script,action,NEW],cwd=here,capture_output=True)
                self.assertEqual(proc.returncode==0,ok,proc.stderr[-250:])
                self.assertEqual(active.read_text(),expected)
            (here/'live').touch()
            choose('select',OLD_SEL,False)
            (here/'live').unlink()
            (nextkit/'test-host-busy').touch()
            choose('select',OLD_SEL,False)
            (nextkit/'test-host-busy').unlink()
            choose('select',NEW_SEL,True)
            self.assertEqual(fallback.read_text(),OLD_SEL)
            (prior/'test-host-busy').touch()
            choose('restore',NEW_SEL,False)
            (prior/'test-host-busy').unlink()
            self.assertEqual(fallback.read_text(),OLD_SEL)
            choose('restore',OLD_SEL,True)
            self.assertFalse(fallback.exists())
            self.assertEqual((prior/'start.sh').read_bytes(),self.control[0]['start.sh'])


if __name__=='__main__':
    os.umask(0o077)
    unittest.main()
