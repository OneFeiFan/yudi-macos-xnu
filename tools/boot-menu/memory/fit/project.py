#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build an alternate, strictly paired xnu.ko on top of the actual EXTENTS1 header."""
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
HOST = runpy.run_path(str(HERE/'host.py'))
EXT = runpy.run_path(str(HERE.parent/'extents/project.py'))
check, digest = HOST['check'], HOST['digest']


def project(dest):
    base = EXT['project'](dest)
    check(base['candidate']=='74782dd2396578cc64e55e5c35905c83f5fb87860c062658aa168dedb8b153b8',
          'unknown control')
    h = dest/'fki_extents.h'
    text = h.read_text()
    def once(x,y):
        nonlocal text
        check(text.count(x)==1,x)
        text=text.replace(x,y)
    start = 'static void yudi_ram_tail('
    once(start,(HERE/'extend.h').read_text()+'\n'+start)
    once('unsigned int initial = r->nr,','int depleted = 0;\n\tunsigned int initial = r->nr,')
    for reason in ('oom2','low'):
        once(f'stop = "{reason}";',f'depleted = 1;\n\t\t\t\t\tstop = "{reason}";')
    end = 'split[4], r->gaps);'
    once(end,end+'\n\tif (depleted)\n\t\tyudi_fill_ram(r, boot, goal, reserve, &trial);')
    h.write_text(text)
    return dict(control=base['candidate'],header=digest(h),extend=digest(HERE/'extend.h'),
                projection=digest(Path(__file__)))
