#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Declare the implicit file read in tzdata_twrp's POST_INSTALL_CMD."""
from pathlib import Path
import sys

def order(path):
    lines = path.read_text().splitlines(True)
    i, = [k for k,v in enumerate(lines) if v.startswith('build ') and '/root/system/bin/tzdata_twrp-timestamp:' in v]
    tz, = [v.split(':', 1)[0].split()[1] for v in lines if v.startswith('build ') and '/system/usr/share/zoneinfo/tzdata:' in v]
    if tz not in lines[i-1] or '|' in lines[i]:
        raise ValueError('unexpected OrangeFox tzdata command')
    lines[i] = lines[i].rstrip()+' | '+tz+'\n'
    path.write_text(''.join(lines))

if __name__=='__main__':
    order(Path(sys.argv[1])/'build-twrp_yudi.ninja')
