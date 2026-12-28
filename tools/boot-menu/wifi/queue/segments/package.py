#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Keep the same REC radio configuration. Pin the split-scan desktop instead."""
from pathlib import Path
from types import FunctionType
import os
import runpy
import sys

HERE=Path(__file__).resolve().parent
BASE=runpy.run_path(str(HERE.parent/'address/package.py'))
PIN='dff1080ce37838eb976437e9fbbfe4ef46a22ce579a8368ff85ad0639153af7e'
KC='8adfdacf08a44d597a889d8ce2a34d23e4ea4022985ca1ee382f40838533427a'
radio=FunctionType(BASE['install_radio'].__code__,dict(BASE,KC=KC))
build=FunctionType(BASE['build'].__code__,dict(BASE,HERE=HERE,PIN=PIN,install_radio=radio))


if __name__=='__main__':
    os.umask(0o077)
    if len(sys.argv)!=5 or Path(sys.argv[4]).is_symlink():
        raise SystemExit('usage: package.py cache menu linked new-output')
    build(*(Path(p).resolve() for p in sys.argv[1:]))
