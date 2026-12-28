#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Operator-only, offline generator for the stopped f64088b9 shutdown signature."""
from hashlib import sha256
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
ORIGINAL = runpy.run_path(str(HERE.parent / 'bsd/stopped-host.py'))
LAUNCHER = 'f64088b9cfadf104ec0f93e8c74951c7c25c6557de6d92048feab3b1f22549e5'
REC_SCRIPT = '26496f21fb7b05d8d8e14a2f0d7b27f5ff7c64ea266e1f68ba34227176982e54'
KC = 'c98763117a056c1a6e19e51e3b8d7dd0be001143addaccbc9b2a3257ad19d448'
# Cumulative nonzero activity before the failure. Both loans were returned.
# Match this incident only, in addition to the existing no-outstanding-pages check.
LOANS = 'enabled=1 stopped=1 seq=0 pages=0 owner=0 wait_mask=0 failed=0 grants=2 bytes=32768 begins=223 sync_fd=220 completed=3 returned=2'


def render():
    code = ORIGINAL['render']()
    if sha256(code.encode()).hexdigest() != '5b3a8c9c07fb5079f58ddfc1a2a828e95fa03eb5f81995e39da7d511c7610838':
        raise ValueError('review the stopped host checks')
    for old, new in (
        (ORIGINAL['LAUNCHER'], LAUNCHER),
        (ORIGINAL['REC_SCRIPT'], REC_SCRIPT),
        ('98ab5934c368bbf1e92595c4f9a7f08eb733196309bba51d9e740bdac95eb22d', KC),
        ('enabled=1 stopped=1 seq=0 pages=0 owner=0 wait_mask=0 failed=0 grants=0 bytes=0 begins=0 sync_fd=0 completed=0 returned=0', LOANS),
    ):
        if code.count(old) != 1:
            raise ValueError('review stopped host field')
        code = code.replace(old, new)
    return code


if __name__ == '__main__':
    sys.stdout.write(render())
