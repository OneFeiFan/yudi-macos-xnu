#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Same cold-attach installation format, pinned to the reviewed station descriptor."""
import os
from pathlib import Path
import runpy
import sys
from types import FunctionType

HERE = Path(__file__).resolve().parent
PIN = '2546937fd2c8ff2fa9bfa6c93c74e86633747af82bea0a52c2d40100d8600d39'


def build(cache, menu, guest, output):
    prior = runpy.run_path(str(HERE.parent/'bsd/package.py'))
    bind = FunctionType(prior['bind'].__code__, dict(prior,HERE=HERE,PIN=PIN))
    assemble = FunctionType(prior['build'].__code__, dict(prior,bind=bind))
    assemble(cache,menu,guest,output)


if __name__ == '__main__':
    os.umask(0o077)
    if len(sys.argv) != 5 or Path(sys.argv[4]).is_symlink():
        raise SystemExit('usage: package.py cache menu linked new-output')
    build(*(Path(p).resolve() for p in sys.argv[1:]))
