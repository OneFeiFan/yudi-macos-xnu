#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Turn the single-image heif-enc fixture into a VIDC access unit. No grid support."""
from pathlib import Path
from struct import unpack_from
import subprocess as sp

sp.run(['ffmpeg','-loglevel','error','-nostdin','-y','-f','rawvideo','-pix_fmt','yuv420p','-s','640x384',
        '-i','input.yuv','-vf','scale=in_range=full:out_range=full','-pix_fmt','rgb24','-frames:v','1','test.png'],check=True)
sp.run(['heif-enc','-q','95','-p','x265:pools=none','-o','test.heic','test.png'],check=True)
src=Path('test.heic').read_bytes()

def box(tag):
    if src.count(tag)!=1:
        raise ValueError('expected one '+str(tag))
    pos=src.index(tag)-4
    end=pos+unpack_from('>I',src,pos)[0]
    if pos<0 or end>len(src) or end<=pos+8:
        raise ValueError('bad box')
    return src[pos+8:end]

if src[8:12]!=b'heic' or b'grid' in src or b'hvc1' not in src:
    raise ValueError('not the expected primary HEVC image')
config=box(b'hvcC')
image=box(b'mdat')
if config[0]!=1 or (config[21]&3)!=3:
    raise ValueError('expected four-byte lengths')
out=bytearray()
types=set()
def take(buf,pos,n):
    if n<2 or pos+n>len(buf):
        raise ValueError('truncated NAL')
    out.extend(b'\x00\x00\x00\x01')
    out.extend(buf[pos:pos+n])
    types.add((buf[pos]>>1)&63)
    return pos+n

p=23
for _ in range(config[22]):
    count=unpack_from('>H',config,p+1)[0]
    p+=3
    for _ in range(count):
        p=take(config,p+2,unpack_from('>H',config,p)[0])
if p!=len(config) or not {32,33,34}.issubset(types):
    raise ValueError('bad parameter sets')
p=0
while p<len(image):
    p=take(image,p+4,unpack_from('>I',image,p)[0])
if not {19,20}.intersection(types):
    raise ValueError('no IDR')
Path('image.annexb').write_bytes(out)
decoded=sp.check_output(['ffmpeg','-loglevel','error','-f','hevc','-i','image.annexb',
                         '-frames:v','1','-f','rawvideo','-'])
if len(decoded)!=640*384*3//2 or any(abs(a-b)>3 for a,b in zip(decoded,Path('input.yuv').read_bytes())):
    raise ValueError('wrong decoded reference')
print('single HEIC reference OK',len(out))
