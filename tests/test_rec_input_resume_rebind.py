# SPDX-License-Identifier: MIT
"""Replay same-name device replacement without disconnect, sleep or a tablet."""
import hashlib
import os
from pathlib import Path
import runpy
from subprocess import run, check_output
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'out/rec-key-resume-1228'
MODULE=runpy.run_path(str(ROOT/'tools/boot-menu/input-resume/rebind.py'))
FIX=runpy.run_path(str(ROOT/'tests/test_rec_input_day.py'))['fixture']
REPO=Path(os.getenv('ANLAND_REPO',ROOT/'out/native-recipe-test/anland.git'))
REV='c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d'
TABLET='78f90046f878afc202cf31e5fe34490f4613f8fd922d9f64751bee439cb11bbf'
STEM='test_rec_input_resume_rebind'
QEMU=os.getenv('QEMU_AARCH64')


@unittest.skipUnless(REPO.is_dir(),'ANLAND_REPO must contain the paired upstream commit')
class Rebind(unittest.TestCase):
    def replay(self,before=False,arm=False):
        OUT.mkdir(mode=0o700,parents=True,exist_ok=True)
        with TemporaryDirectory(dir=OUT) as tmp:
            tree=Path(tmp)
            (MODULE['BASE'] if before else MODULE)['stage'](tree)
            FIX(tree/'tests')
            day=tree/'tests/day.c'
            day.write_text(day.read_text().replace('int main(int argc,char **argv)','int old_case(int argc,char **argv)'))
            hdr=check_output(['git','-C',REPO,'show',REV+':libdisplay_producer/anland_tablet.h'])
            self.assertEqual(hashlib.sha256(hdr).hexdigest(),TABLET)
            (tree/'anland_tablet.h').write_bytes(hdr)
            extra=['-O2','-static'] if arm else ['-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie']
            common=['-Wall','-Wextra','-Werror',*extra,'-I.', '-Itests','-Ivendor/anland/common',
                    '-I/usr/include/libdrm','-I'+str(ROOT/'source/graphics/display-bridge'),
                    '-I'+str(ROOT/'source/xnulinux/kexts/XnuInput')]
            if before: common+=['-DOLD_READER']
            prefix='aarch64-linux-gnu-' if arm else ''
            def invoke(argv,cwd=tree):
                run(['nice','-n','15',*argv],cwd=cwd,check=True,timeout=40,
                    env=dict(os.environ,TMPDIR=tmp,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))
            invoke([prefix+'gcc','-std=gnu11',*common,
                    *['-D'+k+'='+v for k,v in MODULE['FLAGS'].items()],
                    '-c',ROOT/f'tests/{STEM}.c','vendor/anland/common/socket_utils.c'])
            invoke([prefix+'g++','-std=c++17',*common,ROOT/f'tests/{STEM}.cpp',STEM+'.o',
                    'socket_utils.o','-Wl,--wrap=ioctl,--wrap=close','-o','replay'])
            for model in range(2):
                for fallback,held in ([(0,0)] if before else [(0,0),(0,1),(1,0),(1,1)]):
                    sandbox=tree/f'{model}-{fallback}-{held}'
                    sandbox.mkdir()
                    invoke([*([Path(QEMU).resolve()] if arm else []),tree/'replay',
                            str(model),str(fallback),str(held)],sandbox)

    def test_before(self): self.replay(True)
    def test_after(self): self.replay()
    @unittest.skipUnless(QEMU,'set QEMU_AARCH64 for static arm64 replay')
    def test_arm(self): self.replay(arm=True)


if __name__=='__main__':
    unittest.main()
