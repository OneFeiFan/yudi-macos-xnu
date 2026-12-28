#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline USB selector test. Only fixture headers in the temp tree are adapted."""
import os
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
BUILD=runpy.run_path(str(ROOT/'tools/boot-menu/audio-work/build.py'))


def fixture(dest,name,changes):
    text=(ROOT/'tests'/name).read_text()
    for pattern,value in changes:
        if text.count(pattern)!=1:
            raise ValueError('review changed synthetic fixture: '+name)
        text=text.replace(pattern,value)
    (dest/name).write_text(text)


class AudioWork(unittest.TestCase):
    def test_handoff(self):
        out=ROOT/'out/rec-audio-work'
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        with TemporaryDirectory(dir=out) as tmp:
            work=Path(tmp)
            info=BUILD['stage'](work)
            print('staged REC',info['route'],flush=True)
            dest=work/'tests'
            dest.mkdir()
            # Reuse the old mock's PCM ioctls, adding read-only handles whose
            # generation survives SCM_RIGHTS delivery and C1/C4 renumbering.
            fixture(dest,'test_fox_audio_sink.h',[
                ('static unsigned test_card','static _Thread_local unsigned test_card'),
                ('        assert((flags & O_ACCMODE) == O_RDONLY);',
                 '        assert((flags & O_ACCMODE) == O_RDONLY);\n        return proof(test_card);'),
                ('        c->card = test_card;', '''        unsigned char id;
        if (read(fd,&id,1)!=1) {errno=ENODEV;return -1;}
        c->card=id;'''),
                ('        return flow_write(x,n,','        return flow_write(test_card,x,n,')])
            fixture(dest,'test_fox_audio_session.h',[
                ('    assert(!arc_enable(path) && !ya_launch(&out,&cl.fd[AUDIO],path));',
                 '''    assert(!aw_launch(&out,&cl.fd[AUDIO]));
    before_format(sender);''')])
            name='test_fox_audio_work.c'
            (dest/name).write_bytes((ROOT/'tests'/name).read_bytes())
            sp.run(['cc','-std=gnu11','-O1','-g','-Wall','-Wextra','-Werror','-pthread',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                    '-I/usr/include/libdrm','-Ivendor/anland/common','tests/'+name,
                    'vendor/anland/common/socket_utils.c','-o','check'],cwd=work,check=True)
            env={k:v for k,v in os.environ.items() if not k.startswith('YUDI_REC_')}
            sp.run([work/'check'],cwd=work,check=True,timeout=14,
                   env=dict(env,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))


if __name__=='__main__':
    unittest.main()
