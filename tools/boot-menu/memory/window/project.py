#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project three boot samples into the pinned recovery init file without a service."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess as sp

BASE = '670b545b19b6e283adc65fe73063c4ab59db85839667bb4e8279cdd7cd9c2ace'
INIT = '84e7acfcd0ecc8cc81c926419a73aec04ef9995c38d61e6127e20dd8d446ef19'
VERIFY = '3c78c6267f414a697be340c9b8d43a9da2ad6d8108537fc52c855e4483a94871'
NAME = 'system/etc/init/hw/init.rc'
DIR = '/tmp/yudi-memory'
STAGES = ('init', 'services', 'decrypted')
FILES = {'begin': '/proc/uptime', 'boot': '/proc/sys/kernel/random/boot_id',
         'mem': '/proc/meminfo', 'buddy': '/proc/buddyinfo', 'end': '/proc/uptime'}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def digest(p):
    with p.open('rb') as f:
        result = hashlib.sha256()
        for block in iter(lambda: f.read(262144), b''):
            result.update(block)
    return result.hexdigest()


def sample(stage):
    need(stage in STAGES, 'unknown stage')
    return ''.join(f'    copy {src} {DIR}/{stage}.{key}\n' for key, src in FILES.items())


def inject(payload):
    text = payload.decode()
    first, second = '    mount tmpfs tmpfs /tmp\n', '    class_start default\n'
    need(DIR not in text and text.count(first) == text.count(second) == 1 and
         text.index(first) < text.index(second), 'unexpected init layout')
    # Create before /tmp is opened to the shell group. No writes to /data.
    text = text.replace(first, first+f'    mkdir {DIR} 0700 root root\n'+sample('init'))
    text = text.replace(second, sample('services')+second)
    return (text+'\non property:twrp.user.0.decrypt=1\n'+sample('decrypted')).encode()


def entry(stream):
    stream.seek(0)
    seen = None
    count = 0
    limit = os.fstat(stream.fileno()).st_size
    need(0 < limit <= 512*1024*1024, 'bad newc length')
    while stream.tell() < limit:
        offset = stream.tell()
        header = stream.read(110)
        need(header[:6] == b'070701' and len(header) == 110, 'expected newc')
        mode, length, n = (int(header[k:k+8], 16) for k in (14, 54, 94))
        need(1 < n <= 4096, 'invalid name')
        name = stream.read(n)
        need(name[-1:] == b'\0' and b'\0' not in name[:-1], 'corrupt name')
        key = name[:-1].decode().removeprefix('./')
        start = stream.tell()+(-(110+n) % 4)
        end = start+length+(-length % 4)
        need(end <= limit, 'truncated record')
        count += 1
        if key == NAME:
            need(not seen and stat.S_ISREG(mode) and length < 256*1024, 'unexpected init entry')
            stream.seek(start)
            seen = (offset, start, end, stream.read(length))
            need(not any(stream.read(-length % 4)), 'init padding')
        stream.seek(end)
        if key == 'TRAILER!!!':
            need(seen and not length and limit-end <= 4096 and not any(stream.read()), 'bad end')
            return (*seen, count)
    raise ValueError('no trailer')


def project(cpio, verifier, dest):
    need(not dest.exists() and not dest.is_symlink(), 'new output only')
    need(digest(cpio) == BASE and digest(verifier) == VERIFY, 'unexpected CPIO or verifier')
    with cpio.open('rb') as src:
        offset, start, end, old, count = entry(src)
        need(hashlib.sha256(old).hexdigest() == INIT, 'unpaired init file')
        new = inject(old)
        rc = dest.with_suffix('.rc')
        with rc.open('xb') as f:
            f.write(new)
        sp.run([verifier, rc], check=True)
        # Change only filesize, the init text, and its four-byte padding.
        with dest.open('xb') as dst:
            src.seek(0)
            left = offset+54
            while left:
                data = src.read(min(262144, left))
                need(data, 'truncated prefix')
                dst.write(data)
                left -= len(data)
            src.seek(offset+62)
            dst.write(('%08x' % len(new)).encode()+src.read(start-offset-62))
            dst.write(new+b'\0'*(-len(new) % 4))
            src.seek(end)
            shutil.copyfileobj(src, dst, 262144)
        with dest.open('rb') as dst:
            pos, begin, finish, content, records = entry(dst)
            need((offset, start, count, new) == (pos, begin, records, content), 'wrong projection')
            for a, b, limit in ((0, 0, offset+54), (offset+62, offset+62, start-offset-62),
                                (end, finish, cpio.stat().st_size-end)):
                dst.seek(b)
                src.seek(a)
                while limit:
                    n = min(limit, 262144)
                    need(src.read(n) == dst.read(n), 'unrelated CPIO delta')
                    limit -= n
            need(not dst.read(1), 'output tail')
    return dict(cpio=digest(dest), prior=BASE, records=count, rc=digest(rc),
                changed=[NAME], generator=digest(Path(__file__)), verifier=VERIFY)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('cpio', 'verifier', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(json.dumps(project(args.cpio, args.verifier, args.output), sort_keys=True))
