# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay a single opt-in REC consumer without ALSA, evdev or KMS devices."""
import os
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT/'tools/boot-menu/audio-work/workday/build.py'))
fixture = runpy.run_path(str(ROOT/'tests/test_fox_audio_work.py'))['fixture']
OUT = ROOT/'out/rec-workday-audio-1228'


def fixtures(tree):
    tests = tree/'tests'
    tests.mkdir()
    fixture(tests,'test_fox_input_resume.c',[('int main(void)','int unused_input_fixture(void)')])
    fixture(tests,'test_fox_audio_sink.h',[
        ('static unsigned test_card', 'static _Thread_local unsigned test_card'),
        ('#define main unused_rec_entry\n#include "../tools/boot-native/native.c"\n#undef main',
         '#include "test_fox_input_resume.c"'),
        ('        assert((flags & O_ACCMODE) == O_RDONLY);',
         '        assert((flags & O_ACCMODE) == O_RDONLY);\n        return proof(test_card);'),
        ('        c->card = test_card;', '''        unsigned char id;
        if (read(fd,&id,1)!=1) {errno=ENODEV;return -1;}
        c->card=id;'''),
        ('case SNDRV_PCM_IOCTL_PREPARE:', '''case SNDRV_PCM_IOCTL_PREPARE:
        if (suspended && refusals<2) {
            ++entered;
            while (hold) usleep(1000);
            ++refusals;
            errno=EAGAIN;
            return -1;
        }'''),
        ('case SNDRV_PCM_IOCTL_WRITEI_FRAMES: {','''case SNDRV_PCM_IOCTL_WRITEI_FRAMES: {
        assert(test_card==allowed_card);
        if (suspended<2) { ++suspended; errno=ESTRPIPE; return -1; }''')])
    name='test_fox_workday_audio.c'
    (tests/name).write_bytes((ROOT/'tests'/name).read_bytes())


class Workday(unittest.TestCase):
    def setUp(self):
        OUT.mkdir(mode=0o700, exist_ok=True, parents=True)
        scratch = TemporaryDirectory(dir=OUT)
        self.addCleanup(scratch.cleanup)
        self.tree=Path(scratch.name)
        self.meta=BUILD['stage'](self.tree)

    def replay(self, arm=False):
        fixtures(self.tree)
        env={k:v for k,v in os.environ.items() if not k.startswith('YUDI_REC_')}
        env.update(TMPDIR=str(self.tree),ASAN_OPTIONS='detect_leaks=1:halt_on_error=1')
        flags=['-D'+k+'='+v for k,v in BUILD['FLAGS'].items()]
        compiler=(['aarch64-linux-gnu-gcc','-O2','-static'] if arm else
                  ['cc','-O1','-g','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie'])
        sp.run(['nice','-n','15',*compiler,'-std=gnu11','-Wall','-Wextra','-Werror','-pthread',
                '-I/usr/include/libdrm','-Ivendor/anland/common',*flags,'tests/test_fox_workday_audio.c',
                'vendor/anland/common/socket_utils.c','-Wl,--wrap=ioctl','-o','check'],
                cwd=self.tree,env=env,check=True,timeout=60)
        runner=[str(Path(env['QEMU_AARCH64']).resolve())] if arm else []
        sp.run([*runner,'./check'],cwd=self.tree,env=env,check=True,timeout=16)

    def test_host(self):
        self.replay()

    @unittest.skipUnless(os.getenv('QEMU_AARCH64'),'set QEMU_AARCH64 to the static emulator')
    def test_arm64(self):
        self.replay(True)

    def test_cross_grade(self):
        for path in ('keyboard-input.h','native.c','audio-output.h'):
            file=self.tree/'tools/boot-native'/path
            correct=file.read_bytes()
            file.write_bytes((ROOT/'tools/boot-native'/path).read_bytes())
            with self.assertRaisesRegex(ValueError,'changed projection'):
                BUILD['compile_panel'](self.tree,self.meta)
            file.write_bytes(correct)

    @unittest.skipUnless(os.getenv('WORKDAY_REF'),'set WORKDAY_REF to the paired panel')
    def test_rebuild(self):
        self.assertEqual(BUILD['compile_panel'](self.tree,self.meta),
                         BUILD['digest'](Path(os.environ['WORKDAY_REF'])))


if __name__=='__main__':
    unittest.main()
