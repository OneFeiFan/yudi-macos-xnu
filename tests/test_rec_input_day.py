# SPDX-License-Identifier: MIT
"""Replay fresh queued pen strokes on the keyboard-day reader, without hardware."""
import os
from pathlib import Path
import runpy
from subprocess import run
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
FOLDER=ROOT/'tools/boot-menu'
OLD=runpy.run_path(str(FOLDER/'keyboard-day/stage.py'))
OUT=ROOT/'out/rec-input-day-1228'


def fixture(folder):
    original=(ROOT/'tests/test_fox_input_resume.c').read_text()
    for old,new in (
        ('int main(void)','int unused_base_case(void)'),
        ('assert(!stylus && *(int *)arg==CLOCK_BOOTTIME);','''assert(*(int *)arg==CLOCK_BOOTTIME);
        if (stylus) { if (no_clock) {errno=EINVAL;return -1;} return 0; }'''),
        ('"%s",yp_names[0]', '"%s",yp_names[model]'),
        ('if (tip) {setbit(arg,BTN_TOUCH);', '++snapshots; if (tip) {setbit(arg,BTN_TOUCH);'),
        ('axis->maximum=8191;', 'axis->maximum=model ? 16383 : 8191;'),
    ):
        if original.count(old)!=1:
            raise ValueError('review resume test fixture: '+old)
        original=original.replace(old,new)
    folder.mkdir()
    (folder/'input-fixture.c').write_text(original)
    (folder/'day.c').write_bytes((ROOT/'tests/test_rec_input_day.c').read_bytes())


class InputDay(unittest.TestCase):
    def replay(self,before=False,arm=False):
        OUT.mkdir(mode=0o700,parents=True,exist_ok=True)
        with TemporaryDirectory(dir=OUT) as temp:
            tree=Path(temp)
            stage=OLD if before else runpy.run_path(str(FOLDER/'input-day/stage.py'))
            stage['stage'](tree)
            fixture(tree/'tests')
            env=dict(os.environ,TMPDIR=temp,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1')
            flags=['-D'+k+'='+v for k,v in OLD['FLAGS'].items()]
            if before:
                flags.append('-DBEFORE')
            cc=(['aarch64-linux-gnu-gcc','-static','-O2'] if arm else
                ['cc','-g','-O1','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie'])
            run(['nice','-n','15',*cc,'-std=gnu11','-Wall','-Wextra','-Werror',*flags,
                 '-Ivendor/anland/common','-I/usr/include/libdrm','tests/day.c',
                 'vendor/anland/common/socket_utils.c','-Wl,--wrap=ioctl,--wrap=close','-o','replay'],
                cwd=tree,env=env,check=True,timeout=40)
            runner=[str(Path(env['QEMU_AARCH64']).resolve())] if arm else []
            for model in ('0','1'):
                sandbox=tree/model
                sandbox.mkdir()
                run([*runner,tree/'replay',model],env=env,cwd=sandbox,check=True,timeout=8)

    def test_before(self):
        self.replay(before=True)

    def test_after(self):
        self.replay()

    @unittest.skipUnless(os.getenv('QEMU_AARCH64'),'set the local ARM64 emulator path')
    def test_arm64(self):
        self.replay(arm=True)


if __name__=='__main__':
    unittest.main()
