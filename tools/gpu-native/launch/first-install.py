#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Render the guest's first-install job from this release's read-only hostdisk."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
BLOCK = 4096


def render(archive, payload):
    lock = json.loads((HERE/'metal-lock.json').read_bytes())
    data = archive.read_bytes()
    pins = lock['build']['files']
    args = (lock['archive'], pins['Contents/MacOS/TurnipMetal'],
            pins['Contents/Resources/libAdrenoCompiler.dylib'])
    if any(not re.fullmatch('[a-f0-9]{64}', value) for value in args):
        raise ValueError('invalid release digest')
    if sha256(data).hexdigest() != args[0]:
        raise ValueError('unpaired Metal archive')
    padded = data + bytes(-len(data) % BLOCK)
    if payload.read_bytes() != padded:
        raise ValueError('wrong read-only hostdisk payload')
    # The job runs as its own shell script, never interpolated into the tty.
    # Each dd uses a regular destination in a private directory. Keep failure
    # evidence there without ever touching an existing driver.
    installer = (HERE/'install-metal.sh').read_text()
    return f"""#!/bin/sh
set -u
umask 077
(
    set -e
    test "$(id -u)" = 0
    test "$(sw_vers -buildVersion)" = 26B123
    test -c /dev/rmd0
    test -d /Library/GPUBundles && test ! -L /Library/GPUBundles || exit 1
    test ! -e /Library/GPUBundles/TurnipMetal.bundle
    test ! -L /Library/GPUBundles/TurnipMetal.bundle
    test ! -e /Library/GPUBundles/XnuCpuMetal.bundle
    test ! -L /Library/GPUBundles/XnuCpuMetal.bundle
    stage=$(/usr/bin/mktemp -d /private/var/tmp/yudi-metal.XXXXXXXX)
    cd "$stage"
    echo "YUDI_METAL_STAGE $stage"
    /bin/dd if=/dev/rmd0 of=blocks bs={BLOCK} count={len(padded)//BLOCK}
    test "$(stat -f %z blocks)" = {len(padded)}
    printf '%s  blocks\\n' '{sha256(padded).hexdigest()}' | /usr/bin/shasum -a 256 -c
    /bin/dd if=blocks of=metal.tgz bs={len(data)} count=1
    test "$(stat -f %z metal.tgz)" = {len(data)}
    /bin/sh -s -- {' '.join(args)} absent <<'YUDI_SIGNED_INSTALL'
{installer.rstrip()}
YUDI_SIGNED_INSTALL
    rm blocks metal.tgz
    cd /
    rmdir "$stage"
)
result=$?
echo "YUDI_METAL_RESULT $result"
exit "$result"
"""


if __name__ == '__main__':
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('archive', 'payload', 'output'):
        cli.add_argument(name, type=Path)
    opts = cli.parse_args()
    job = render(opts.archive, opts.payload)
    with opts.output.open('x') as f:
        f.write(job)
    print('FIRST_INSTALL_SHA256', sha256(job.encode()).hexdigest())
