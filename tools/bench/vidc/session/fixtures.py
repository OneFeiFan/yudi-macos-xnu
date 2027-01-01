#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Create 8 IDR samples and 8 independent images, with different luma per frame."""
import subprocess as sp
import re
import sys
from pathlib import Path

def decode(au):
    raw=sp.check_output(['ffmpeg','-v','error','-f','hevc','-i','pipe:0','-frames:v','1',
                            '-f','rawvideo','-'],input=au)
    uv=bytearray(640*192)
    uv[::2],uv[1::2]=raw[245760:307200],raw[307200:]
    return raw[:245760]+uv

def canonical(data):
    nals=[n for n in re.split(b'\x00\x00\x00?\x01',data) if n]
    param=[n for n in nals if n[0]>>1 in (32,33,34)]
    image=[n for n in nals if n[0]>>1 in (19,20)]
    assert [n[0]>>1 for n in param]==[32,33,34] and len(image)==1
    return b''.join(b'\0\0\0\1'+n for n in param+image)

if __name__=='__main__':
    root=Path(__file__).resolve().parent.parent
    work=Path(sys.argv[1])
    work.mkdir(exist_ok=False)
    for i in range(8):
        # Independently decodable, in display order. The index survives color conversion.
        rows=[bytes([64+4*i+j])*320+bytes([176-4*i+j])*320 for j in (0,24)]
        yuv=rows[0]*192+rows[1]*192+bytes([128])*(640*192)
        (work/'input.yuv').write_bytes(yuv)
        sp.run(['ffmpeg','-loglevel','error','-nostdin','-y','-f','rawvideo','-pix_fmt','yuv420p',
                '-s','640x384','-r','30','-i','input.yuv','-frames:v','1','-c:v','libx265','-preset',
                'ultrafast','-x265-params','pools=none:frame-threads=1:log-level=error:keyint=1:repeat-headers=1:bframes=0:qp=16',
                '-f','hevc','single.hevc'],cwd=work,check=True)
        sp.run([sys.executable,'-IB',root/'heic.py'],cwd=work,check=True)
        for mode,source in enumerate(['single.hevc','image.annexb'],1):
            au=canonical((work/source).read_bytes())
            pixels=decode(au)
            assert len(pixels)==len(yuv) and all(abs(p-q)<=3 for p,q in zip(pixels,yuv))
            (work/f'{mode}-{i}.bin').write_bytes(au)
            (work/f'{mode}-{i}.raw').write_bytes(pixels)
        (work/f'{i}.heic').write_bytes((work/'test.heic').read_bytes())
    for mode in (1,2):
        assert len(set((work/f'{mode}-{i}.bin').read_bytes() for i in range(8)))==8
    print('YUDI_FIXTURE eight distinct samples in each mode')
