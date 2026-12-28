#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Same cold-attach installation format, pinned to the reviewed controller capability query."""
import os
from pathlib import Path
import runpy
import sys
from types import FunctionType

HERE = Path(__file__).resolve().parent
PIN = '31781a6a11fc2685637e8e3d915b7627cdd9efe5dd68ce10b7129f124d7604bb'


def build(cache, menu, guest, output):
    prior = runpy.run_path(str(HERE.parent/'bsd/package.py'))
    # The base installer also pins the controller separately from the KC.
    # Update only the fresh kit's desktop verifier, never the deployed recipe.
    def install_pin(path, old, new, count=1):
        prior['replace'](path, old, new, count)
        if old == 'rec-queue-init-v1':
            prior['need'](path.name == 'check.py' and new == 'rec-queue-bsd-v1',
                          'changed desktop verifier')
            attr = "r['objects']['controller-probe.o']=="
            prior['replace'](path,
                attr+"'ab5890fef179140a0d9777c1b2e5a5eeef71d26c1abecefb9ee12df253d3e6c5'",
                attr+"'a926f3e86a6df03cec730648a2ebcaf35ebeebac57e0870c022456eea367910c'")

    bind = FunctionType(prior['bind'].__code__, dict(prior,HERE=HERE,PIN=PIN,replace=install_pin))
    assemble = FunctionType(prior['build'].__code__, dict(prior,bind=bind))
    assemble(cache,menu,guest,output)


if __name__ == '__main__':
    os.umask(0o077)
    if len(sys.argv) != 5 or Path(sys.argv[4]).is_symlink():
        raise SystemExit('usage: package.py cache menu linked new-output')
    build(*(Path(p).resolve() for p in sys.argv[1:]))
