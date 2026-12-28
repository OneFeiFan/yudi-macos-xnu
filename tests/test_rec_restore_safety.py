#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Clean CI. Compile the actual review and execute both selectors on isolated synthetic kits."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
MENU=ROOT/'tools/boot-menu'
S=runpy.run_path(str(MENU/'restore-safety/stage.py'))
BASE=(ROOT/'tools/installer/select-kit.sh').read_text()
GUI=(MENU/'yudi-once.hpp').read_text()
CURRENT,FAILED,OLD=(S[k] for k in ['CURRENT','FAILED','OLD'])
REAL=(CURRENT,FAILED,OLD)


def config(h):
    return 'revision=kit-'+h[:16]+'\nlauncher_sha256='+h+'\n'


def put(p,data,mode=0o600):
    p.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
    p.write_text(data)
    p.chmod(mode)


def history(root,current,before):
    p=root/('selection-kit-'+current[:16])/'before.conf'
    put(p,config(before))
    return p


class Selection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.temp=Path(temp.name).resolve()
        cls.code=S['selector'](BASE)
        cls.gui=S['header'](GUI)
        put(cls.temp/'yudi-once.hpp',cls.gui)
        cls.review=cls.temp/'reader'
        sp.run(['c++','-std=c++14','-Wall','-Wextra','-Werror','-I',cls.temp,
                '-x','c++','-','-o',cls.review],check=True,text=True,input='''
#include "yudi-once.hpp"
#include <cstdio>
int main(int argc, char **argv) {
    if (argc!=2) return 2;
    auto pair=yudi::review(argv[1]);
    if (pair.valid()) puts(pair.previous.c_str());
}
''')

    def setUp(self):
        scratch=tempfile.TemporaryDirectory(dir=self.temp)
        self.addCleanup(scratch.cleanup)
        self.root=root=Path(scratch.name)
        self.active=root/'active.conf'
        self.ids=[]
        for tag in ['current','failed','old','next']:
            body='''#!/bin/sh
set -eu
test "$1" = --check
test ! -f "$(dirname "$0")/broken"
if [ "${2:-}" = recovery ]; then echo YUDI_RECOVERY_READY=1; fi
echo YUDI_RELEASE_VERIFIED
'''
            if tag=='failed':
                body='echo ran >> touched\n'+body
            body+='# '+tag+'\n'
            ident=S['digest'](body)
            self.ids.append(ident)
            folder=self.release(ident)
            put(folder/'start.sh',body,0o700)
            for item in ['WORK-DISK','GRAPHICS','MACOS-BUILD','guest/yudi-payload.img','firmware/trustcache.bin']:
                put(folder/item,item)
        self.cur,self.bad,self.old,self.good=self.ids
        put(self.active,config(self.cur))
        self.first=history(root,self.cur,self.bad)
        self.second=history(root,self.bad,self.old)
        self.rescue=('restore-past-failed',*self.ids[:3])
        self.edges=[(p,p.stat().st_ino,p.read_bytes()) for p in [self.first,self.second]]
        for name in ['boot_a','recovery_a','notes','yudi-recovery.sh']:
            put(root/name,name)
        put(root/'fsync','''#!/usr/bin/python3
import os,sys
s=sys.argv[1]
with open("order","a") as f: f.write("sync "+os.path.basename(s)+"\\n")
where=os.getenv("FAIL_AT")
if (where=="before" and s.endswith(("/bound","/new","/saved"))) or (
    where=="after" and os.path.exists("published") and s==os.getcwd()):
    sys.exit(1)
fd=os.open(s,os.O_RDONLY)
os.fsync(fd)
os.close(fd)
''',0o700)

    def release(self,h):
        return self.root/'releases'/('kit-'+h[:16])

    def invoke(self,*args,base=False,**env):
        script=BASE if base else self.code
        preamble=r'''getprop() {
 case "$1" in
    ro.product.device) echo yudi;;
    ro.boot.slot_suffix) echo "${SLOT:-_a}";;
    twrp.user.0.decrypt) echo 1;;
    init.svc.recovery) echo "${SERVICE:-running}";;
    *) exit 44;;
 esac
}
mv() {
    if [ "$2" = "$PWD/active.conf" ]; then
        echo "mv $(basename "$1")" >>order
        cat "$1" >>published
    fi
    command mv "$@"
}
'''
        for real,fake in zip(REAL,self.ids):
            script=script.replace(real,fake)
        for key,file in [('2e195ee42079','notes'),('3f9e14d51463','yudi-recovery.sh'),
                         ('4a478ef84f44','boot_a'),('917d5ad61f90','recovery_a')]:
            if not base:
                real,=[word for word in script.split() if word.startswith(key)]
                script=script.replace(real,S['digest'](file))
        owner=f'{os.getuid()}:{os.getgid()}:'
        for old,new in (('/data/adb/yudi-macos',self.root),
                        ('/data/adb/modules/yudi.macos.launcher/launch.sh',ROOT/'magisk/launch.sh'),
                        ('/system/bin/yudi-launch.sh',ROOT/'magisk/launch.sh'),
                        ('/system/bin/yudi-recovery.sh',self.root/'yudi-recovery.sh'),
                        ('test -b /dev/block/by-name/', 'test -f '+str(self.root)+'/'),
                        ('/dev/block/by-name/',str(self.root)+'/'),
                        ('/sys/kernel/notes',self.root/'notes'),
                        ('/sys/',str(self.root)+'/'),
                        ('/tmp/yudi-recovery-live',self.root/'busy'),
                        ('"$(id -u)" = 0','1 = 1'),('0:0:700',owner+'700'),('0:0:600:1',owner+'600:1')):
            script=script.replace(old,str(new))
        before=self.active.read_bytes()
        result=sp.run(['sh','-s','--',*args],input=preamble+script,cwd=self.root,text=True,
                      capture_output=True,timeout=15,
                      env=dict(env,PATH=f'{self.root}:/usr/bin:/bin'))
        if not base:
            self.assertFalse((self.root/'touched').exists(),'executed rejected launcher')
            changes=self.root/'published'
            if changes.exists():
                self.assertNotIn(config(self.bad),changes.read_text())
        if result.returncode and env.get('FAIL_AT')!='after':
            self.assertEqual(self.active.read_bytes(),before)
        self.assertFalse(list(self.root.glob('.selection-*')))
        return result

    def ok(self,*args,**env):
        r=self.invoke(*args,**env)
        self.assertEqual(r.returncode,0,r.stderr+r.stdout)

    def refuse(self,*args,**env):
        r=self.invoke(*args,**env)
        self.assertNotEqual(r.returncode,0,r.stdout)
        return r.stderr

    def original_edges(self):
        for path,ino,data in self.edges:
            self.assertEqual((path.stat().st_ino,path.read_bytes()),(ino,data))

    def test_baseline_allows_known_failure(self):
        self.ok('restore-reviewed',self.cur,self.bad,base=True)
        self.assertTrue((self.root/'touched').exists())
        self.assertEqual(self.active.read_text(),config(self.bad))

    def test_fox_full_hash_and_ordinary_paths(self):
        put(self.active,config(CURRENT))
        p=history(self.root,CURRENT,FAILED)
        def review():
            return sp.check_output([self.review,self.root],text=True).strip()
        self.assertEqual(review(),'')
        alternate=FAILED[:-1]+'e'
        put(p,config(alternate))
        self.assertEqual(review(),alternate)
        put(p,config(OLD))
        put(self.root/'.recovery-result','status=failed\nreason=halt-unconfirmed\n')
        self.assertEqual(review(),OLD)
        with self.assertRaises(ValueError): S['selector'](BASE+'\n')
        with self.assertRaises(ValueError): S['header'](GUI+'\n')

    def test_selection_refused_preserves_history(self):
        for args in [('select',self.bad),('restore',self.cur),('restore-reviewed',self.cur,self.bad)]:
            self.assertIn('known-failed-launcher',self.refuse(*args))
        self.assertIn('known-failed-launcher',self.refuse('restore',self.cur,SERVICE='stopped'))
        self.original_edges()

    def test_normal_select_restore_and_stop_sync(self):
        self.ok('select',self.good)
        self.assertEqual(self.active.read_text(),config(self.good))
        self.assertEqual((self.root/'order').read_text().splitlines(),
                         ['sync before.conf','sync selection-kit-'+self.good[:16],
                          'sync '+self.root.name,'sync new','mv new','sync '+self.root.name])
        self.ok('restore-reviewed',self.good,self.cur)
        self.assertEqual(self.active.read_text(),config(self.cur))
        self.original_edges()

    def test_escape_if_failure_already_active(self):
        put(self.active,config(self.bad))
        self.ok('restore-reviewed',self.bad,self.old)
        self.assertEqual(self.active.read_text(),config(self.old))

    def test_wrong_chain_and_busy(self):
        self.refuse(*self.rescue,SLOT='_b')
        self.refuse(*self.rescue,SERVICE='stopped')
        self.refuse('restore-past-failed',self.cur,self.good,self.old)
        self.refuse('restore-past-failed',self.cur,self.bad,self.good)
        self.refuse('restore-past-failed',self.good,self.bad,self.old)
        for name in ['.fox-next','.upgrade-pending','busy','module/xnu','module/yudi_scanout']:
            f=self.root/name
            f.mkdir(parents=True)
            self.refuse(*self.rescue)
            f.rmdir()
        self.original_edges()
        put(self.first,config(self.good))
        self.refuse(*self.rescue)
        put(self.first,config(self.bad))
        put(self.second,config(self.good))
        self.refuse(*self.rescue)

    def test_wrong_properties_or_disk(self):
        for item in [self.root/s for s in ['notes','yudi-recovery.sh','boot_a','recovery_a']]+[
                self.release(self.old)/'WORK-DISK',self.release(self.bad)/'start.sh']:
            original=item.read_text()
            item.write_text('mismatch')
            self.refuse(*self.rescue)
            item.write_text(original)
        put(self.release(self.old)/'broken','')
        self.refuse(*self.rescue)
        self.original_edges()

    def test_history_alias(self):
        second=self.second
        linked=self.root/'alias'
        os.link(second,linked)
        self.refuse(*self.rescue)
        second.unlink()
        second.symlink_to(linked)
        self.refuse(*self.rescue)

    def test_rescue_exactly_one_publication(self):
        self.ok(*self.rescue)
        self.assertEqual(self.active.read_text(),config(self.old))
        self.assertEqual((self.root/'published').read_text(),config(self.old))
        self.assertEqual((self.root/'order').read_text().splitlines(),
                         ['sync bound','mv bound','sync '+self.root.name])
        self.original_edges()
        self.refuse(*self.rescue)

    def test_before_and_after_fsync_errors(self):
        for phase in ['before','after']:
            self.assertIn('YUDI_SELECTION_UNCONFIRMED',self.refuse(*self.rescue,FAIL_AT=phase))
            self.assertEqual(self.active.read_text(),config(self.cur if phase=='before' else self.old))
            self.original_edges()

    def test_normal_before_and_after_fsync_errors(self):
        for phase in ['before','after']:
            self.assertIn('YUDI_SELECTION_UNCONFIRMED',self.refuse('select',self.good,FAIL_AT=phase))
            self.assertEqual(self.active.read_text(),config(self.cur if phase=='before' else self.good))
            self.original_edges()
        self.assertEqual((self.root/('selection-kit-'+self.good[:16])/'before.conf').read_text(),config(self.cur))


class Menu(unittest.TestCase):
    def test_real_swipe_handler_accepts_neighbour_only(self):
        # Replay the real GUIAction, not just the review() helper. Do not
        # dispatch a command or expose an unreviewed intermediate target.
        mod=runpy.run_path(str(ROOT/'tests/test_fox_restore.py'))
        harness=mod['Review']
        scratch=tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        folder=Path(scratch.name)
        put(folder/'yudi-once.hpp',S['header'](GUI))
        put(folder/'orangefox.patch',(MENU/'orangefox.patch').read_text())
        harness.setUp.__globals__.update(MENU=folder,CURRENT=CURRENT,BEFORE=FAILED)
        harness.setUpClass()
        self.addCleanup(harness.doClassCleanups)
        ui=harness()
        self.addCleanup(ui.doCleanups)
        ui.setUp()
        ui.run_case('restore')
        neighbour=FAILED[:-1]+'e'
        ui.record.write_text(config(neighbour))
        ui.run_case('restore',CURRENT+' '+neighbour+'\nrestore\n')


if __name__=='__main__':
    unittest.main()
