# SPDX-License-Identifier: GPL-3.0-or-later
"""Compare the projected old and new native worker on a fake PCM device."""
import os
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT/'tools/boot-menu/audio-work/resume/build.py'))
fixture = runpy.run_path(str(ROOT/'tests/test_fox_audio_work.py'))['fixture']


class AudioResume(unittest.TestCase):
    def check_worker(self, before=False, repeated=False):
        out = ROOT/'out/rec-audio-resume'
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        with TemporaryDirectory(dir=out) as tmp:
            tree = Path(tmp)
            BUILD['stage'](tree,baseline=before)
            tests = tree/'tests'
            tests.mkdir()
            fixture(tests,'test_fox_audio_sink.h',[
                ('case SNDRV_PCM_IOCTL_PREPARE:', '''case SNDRV_PCM_IOCTL_PREPARE:
        assert(fd==selected);
        if (refusals<refuse_n) {++refusals; errno=reason;return -1;}'''),
                ('case SNDRV_PCM_IOCTL_WRITEI_FRAMES: {','''case SNDRV_PCM_IOCTL_WRITEI_FRAMES: {
        assert(fd==selected);
        if (blocked<block_n) {++blocked;packet(700);errno=ESTRPIPE;return -1;}''')])
            name = 'test_fox_audio_resume.c'
            (tests/name).write_bytes((ROOT/'tests'/name).read_bytes())
            flags = ['-D'+k+'='+v for k,v in BUILD['J']['FLAGS'].items()]
            if before:
                flags.append('-DBEFORE=1')
            if repeated:
                flags.append('-DREPEATED=1')
            sp.run(['cc','-std=gnu11','-O1','-g','-Wall','-Wextra','-Werror','-pthread',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                    '-I/usr/include/libdrm','-Ivendor/anland/common',*flags,'tests/'+name,
                    'vendor/anland/common/socket_utils.c','-o','check'],cwd=tree,check=True)
            env = {k:v for k,v in os.environ.items() if not k.startswith('YUDI_REC_')}
            sp.run([tree/'check'],cwd=tree,check=True,timeout=12,
                   env=dict(env,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))

    def test_1_original(self):
        self.check_worker(True)

    def test_2_resume(self):
        self.check_worker()

    def test_3_repeated(self):
        self.check_worker(repeated=True)


if __name__=='__main__':
    unittest.main()
