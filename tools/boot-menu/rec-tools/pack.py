#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble the REC helpers into one directory for /data/adb/yudi-tools."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent


def pack(output, arch='arm64'):
    output.mkdir(mode=0o700)
    script = output/'yudi.sh'
    script.write_bytes((HERE/'yudi.sh').read_bytes())
    subprocess.run(['sh', '-n', script], check=True)
    # Fixed flags keep the static binary reproducible for one Go release.
    subprocess.run(['go', 'build', '-trimpath', '-buildvcs=false', '-ldflags=-s -w -buildid=', '-o', output.absolute()/'yudi-host', '.'],
                   cwd=HERE/'host', check=True, env=dict(os.environ, CGO_ENABLED='0', GOOS='linux', GOARCH=arch))
    for path in (script, output/'yudi-host'):
        path.chmod(0o700)
        print(sha256(path.read_bytes()).hexdigest(), '', path.name)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='new directory')
    parser.add_argument('--arch', choices=('arm64', 'amd64'), default='arm64', help='amd64 is for the tests')
    args = parser.parse_args()
    pack(args.output, args.arch)
