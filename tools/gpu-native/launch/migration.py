#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Wrap the signed bundle and its checked guest installer for local transfer."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import tarfile

HERE = Path(__file__).resolve().parent


def digest(file):
    with file.open('rb') as stream:
        return hashlib.file_digest(stream,'sha256').hexdigest()


def build(archive, previous, output):
    lock=json.loads((HERE/'metal-lock.json').read_bytes())
    files=lock['build']['files']
    current=files['Contents/MacOS/TurnipMetal']
    library=files['Contents/Resources/libAdrenoCompiler.dylib']
    if digest(archive)!=lock['archive'] or previous==current:
        raise ValueError('wrong archive or unchanged driver')
    args=[lock['archive'],current,library,previous]
    if any(not re.fullmatch('[0-9a-f]{64}',item) for item in args if item!='absent'):
        raise ValueError('expected pinned SHA-256')
    if previous!='absent' and not re.fullmatch('[0-9a-f]{64}',previous):
        raise ValueError('previous driver digest is required')
    command=('exec /bin/sh ./install-metal.sh '+' '.join(args)+'\n').encode()
    with tarfile.open(output,mode='x',format=tarfile.USTAR_FORMAT) as tar:
        for name,data in [('metal.tgz',archive.read_bytes()),('install-metal.sh',(HERE/'install-metal.sh').read_bytes()),('apply.sh',command)]:
            item=tarfile.TarInfo(name)
            item.mode=0o600
            item.size=len(data)
            tar.addfile(item,io.BytesIO(data))
    return digest(output)


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('previous',help='installed TurnipMetal executable SHA-256 or absent')
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    print(build(args.archive,args.previous,args.output))
