#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replay menu-to-playback with the actual joint projection and no hardware."""
import os
from pathlib import Path
import runpy
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
JOINT=runpy.run_path(str(ROOT/'tools/boot-menu/audio-work/joint/build.py'))
fixture=runpy.run_path(str(ROOT/'tests/test_fox_audio_work.py'))['fixture']


def mock_files(tree):
    launch=JOINT['LAUNCH']
    menu=tree/'owner-reference'
    # Only copy the launcher C input into the scratch overlay. Never run the
    # complete recovery owner. Its device and preflight operations stay absent.
    (tree/launch['D']).mkdir()
    for name in ('local.c','local.h'):
        f=launch['D']/name
        (tree/f).write_bytes((menu/f).read_bytes())
    text=(menu/launch['SHELL']).read_text()
    def block(a,b):
        start=text.index(a)
        return text[start:text.index(b,start)]
    stub='set -eu\n'+block('unset YUDI_REC_ARC','bin=/system/bin')+'''[ "$1" = run ]
work=.
native=./app
base=trial
socket=display
tag=trial
release=.
exec 8>selection
'''+block('} 7>&-\nYUDI_REC_ARC','for n in $(seq 1 100)')+'''while [ ! -f ready ]; do
    kill -0 "$display"
    sleep .01
done
'''+block('status=0\nYUDI_REC_ARC','    ( verify_frames )')+'''    wait "$display"
fi
'''
    if '/system/' in stub or '/dev/' in stub.replace('2>/dev/null','') or '/data/' in stub:
        raise ValueError('review changed owner sections')
    (tree/'owner.sh').write_text(stub)
    (tree/'start.sh').write_text('set -eu\n[ "$2" = recovery ]\n[ "$YUDI_REC_ARC" = 1 ]\n')
    dest=tree/'tests'
    dest.mkdir()
    fixture(dest,'test_fox_audio_joint.c',[])
    fixture(dest,'test_fox_audio_sink.h',[
        ('    assert(flags & O_NONBLOCK);','''    if (!strncmp(name,"/dev/snd/controlC",17)) {
        if (strcmp(name,"/dev/snd/controlC1")) {errno=ENOENT; return -1;}
        int p[2];
        assert(!pipe2(p,O_CLOEXEC|O_NONBLOCK));
        close(p[1]);
        return p[0];
    }
    assert(flags & O_NONBLOCK);'''),
        ('    case SNDRV_PCM_IOCTL_INFO: {','''    case SNDRV_CTL_IOCTL_PCM_NEXT_DEVICE: {
        int *id=ptr;
        *id=*id==-1 ? 2 : -1;
        return 0;
    }
    case SNDRV_CTL_IOCTL_PCM_INFO: {
        struct snd_pcm_info *i=ptr;
        assert(i->stream==SNDRV_PCM_STREAM_PLAYBACK && i->device==2);
        i->card=1;
        return 0;
    }
    case SNDRV_PCM_IOCTL_INFO: {''')])
    fixture(dest,'test_fox_audio_session.h',[
        ('    assert(!arc_enable(path) && !ya_launch(&out,&cl.fd[AUDIO],path));',
         '''    assert(!aw_launch(&out,&cl.fd[AUDIO]) && !opens);
    ready();'''),
        ('    for (int i=0;i<CHANNELS;i++) if (i!=AUDIO) close(channels[i]);',
         '''    data_pair[0]=cl.fd[DATA]; cl.fd[DATA]=-1;
    data_pair[1]=channels[DATA];
    for (int i=0;i<CHANNELS;i++) if (i!=AUDIO && i!=DATA) close(channels[i]);''')])


class AudioJoint(unittest.TestCase):
    def test_joint(self):
        out=ROOT/'out/rec-audio-joint'
        out.mkdir(exist_ok=True,mode=0o700,parents=True)
        with TemporaryDirectory(dir=out) as tmp:
            tree=Path(tmp)
            meta=JOINT['stage'](tree)
            print('joint sources',meta['joint'],'owner',meta['owner'],flush=True)
            mock_files(tree)
            flags=['-D'+k+'='+v for k,v in JOINT['FLAGS'].items()]
            sp.run(['cc',*flags,'-std=gnu11','-O1','-g','-Wall','-Wextra','-Werror','-pthread',
                    '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
                    '-I/usr/include/libdrm','-Ivendor/anland/common','tests/test_fox_audio_joint.c',
                    'vendor/anland/common/socket_utils.c','-o','app'],cwd=tree,check=True)
            env={k:v for k,v in os.environ.items() if not k.startswith('YUDI_REC_')}
            p=sp.run([tree/'app'],cwd=tree,env=dict(env,YUDI_REC_PLAYBACK='reject-me',
                     ASAN_OPTIONS='detect_leaks=1:halt_on_error=1'),timeout=13)
            if (tree/'trial.native.log').exists():
                print((tree/'trial.native.log').read_text())
            p.check_returncode()


if __name__=='__main__':
    unittest.main()
