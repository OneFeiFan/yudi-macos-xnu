#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Use only synthetic, isolated owner sections. Never execute the REC script."""
from pathlib import Path
import os
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
TOOLS=ROOT/'tools/boot-menu/audio-work'
LAUNCH=runpy.run_path(str(TOOLS/'launch/build.py'))
ROUTE=runpy.run_path(str(TOOLS/'build.py'))
FIXTURE=runpy.run_path(str(ROOT/'tests/test_fox_audio_work.py'))['fixture']


class AudioLaunch(unittest.TestCase):
    def test_parent(self):
        out=ROOT/'out/rec-audio-launch'
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        with TemporaryDirectory(dir=out) as tmp:
            w=Path(tmp)
            info=LAUNCH['stage'](w)
            print('foreground',info['source'],'owner',info['script'],flush=True)
            # Stage AUDIO-13 in a separate scratch input, then put only the
            # foreground C files beside it. The locked base is never changed.
            app=w/'replay'
            app.mkdir()
            route=ROUTE['stage'](app)
            print('AUDIO-13',route['route'],flush=True)
            (app/LAUNCH['D']).mkdir()
            for f in ('local.c','local.h'):
                path=LAUNCH['D']/f
                (app/path).write_bytes((w/path).read_bytes())
            script=(w/LAUNCH['SHELL']).read_text()
            def block(a,b):
                return script[script.index(a):script.index(b,script.index(a))]
            # Only the new projection and PID/lock operations, with fake
            # preflight, display and bridge. Not even a call to getprop.
            first=block('unset YUDI_REC_ARC','bin=/system/bin')
            launch=block('} 7>&-\nYUDI_REC_ARC','for n in $(seq 1 100)')
            ready=block('status=0\nYUDI_REC_ARC','    ( verify_frames )')
            stub='set -eu\n'+first+'''[ "$1" = run ]
work=.
native=./app
release=.
socket=display
base=trial
tag=sample
exec 8>./selection
./app preflight
'''+launch+'''./app pidcheck
'''+ready+'''    ./app after
fi
wait "$display"
echo done > returned
'''
            self.assertNotIn('/system/',stub)
            self.assertNotIn('/dev/snd',stub)
            (app/'owner.sh').write_text(stub)
            (app/'start.sh').write_text('set -eu\n[ "$2" = recovery ]\n./app bridge\n')
            dest=app/'tests'
            dest.mkdir()
            FIXTURE(dest,'test_fox_audio_sink.h',[
                ('    assert(flags & O_NONBLOCK);','''    if (!strncmp(name,"/dev/snd/controlC",17)) {
        assert((flags&O_ACCMODE)==O_RDONLY && (flags&O_NONBLOCK) && (flags&O_CLOEXEC));
        test_card=(unsigned)atoi(name+17);
        return proof(test_card);
    }
    assert(flags & O_NONBLOCK);'''),
                ('        c->card = test_card;', '''        unsigned char id;
        if (read(fd,&id,1)!=1) {errno=ENODEV;return -1;}
        c->card=id;'''),
                ('    case SNDRV_PCM_IOCTL_INFO: {','''    case SNDRV_CTL_IOCTL_PCM_NEXT_DEVICE: {
        int *id=ptr;
        *id=*id==-1 ? 2 : -1;
        return 0;
    }
    case SNDRV_CTL_IOCTL_PCM_INFO: {
        struct snd_pcm_info *i=ptr;
        assert(i->stream==SNDRV_PCM_STREAM_PLAYBACK && i->device==2);
        unsigned char card;
        assert(read(fd,&card,1)==1);
        if (card==3) {errno=ENOENT;return -1;}
        i->card=card;
        strcpy((char*)i->name,"Test USB\\n<1>");
        return 0;
    }
    case SNDRV_PCM_IOCTL_INFO: {''')])
            c='tests/test_fox_audio_launch.c'
            (app/c).write_bytes((ROOT/c).read_bytes())
            sp.run(['cc','-std=gnu11','-O1','-Wall','-Wextra','-Werror','-pthread',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                    '-I/usr/include/libdrm','-Ivendor/anland/common',c,
                    'vendor/anland/common/socket_utils.c','-o','app'],cwd=app,check=True)
            env={k:v for k,v in os.environ.items() if not k.startswith('YUDI_REC_')}
            p=sp.run([app/'app'],cwd=app,timeout=20,
                   env=dict(env,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'))
            if p.returncode and (app/"trial.native.log").exists(): print((app/"trial.native.log").read_text())
            p.check_returncode()


if __name__=='__main__':
    unittest.main()
