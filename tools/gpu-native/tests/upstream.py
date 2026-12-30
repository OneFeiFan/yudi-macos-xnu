#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""TurnipMetal's kernel tests with what is different on KGSL.

usage: upstream.py TURNIPMETAL OUTPUT
Every change is exact and must apply once. All other cases run as they are.
"""
from pathlib import Path
import sys

CHANGES = {
    'gpu-device.cpp': [
        # Which ring hung is known once KGSL killed it, as a recovery begins with.
        ('CHECK(!rig.step() && rig.onRing(High)==1 && rig.rings.current()==Low);', 'CHECK(!rig.step() && rig.onRing(High)==1);'),
        # KGSL lets us have 192 GiB, not 512.
        ('std::vector<GpuRange> taken(113);', 'std::vector<GpuRange> taken(33);'),
        # One page all over a range is for sparse memory, which there is not.
        ('across();zeros();cpuLocks();', 'across();cpuLocks();'),
        # Programs other than the desktop take turns between jobs, not within
        # one: a short job still comes before the rest of a long queue.
        ('rig.ran.size()==11 && rig.ran[0]==1 && rig.ran[1]==100',
         'rig.ran.size()==11 && rig.ran[0]==100 && (rig.ran[1]==1 || rig.ran[2]==1)'),
        ('(rig.ran==Tags{3,10,11,12,13,2,100})', '(rig.ran==Tags{3,100,10,11,12,13,2})'),
        # An endless job keeps the equals waiting until KGSL kills its context.
        ('    CHECK(!rig.ring_failures && rig.onRing()==2);\n    rig.work(400000000);\n    CHECK(rig.ran==Tags{5} && rig.onRing()==1);\n'
         '    ticks(2);\n    CHECK(rig.ring_failures==1);\n    a.submit(aq.handle,{{a.ib(6)}});\n    CHECK(rig.onRing()==1);\n    rig.recover(false);\n',
         '    CHECK(rig.onRing()==2 && rig.ran.empty());\n    rig.kill();\n    rig.interrupt();\n    CHECK(rig.rings.broken(rig.rings.current()));\n'
         '    a.submit(aq.handle,{{a.ib(6)}});\n    rig.recover(true);\n    rig.work();\n'),
    ],
}

source, output = Path(sys.argv[1])/'tests/kernel', Path(sys.argv[2])
for name, changes in CHANGES.items():
    text = (source/name).read_text()
    for old, new in changes:
        if text.count(old) != 1:
            raise SystemExit(f'review {name}: {old.strip().splitlines()[0]}')
        text = text.replace(old, new)
    first = text.index('static void zeros()\n')
    text = text[:first]+text[text.index('\n}\n', first)+3:]
    (output/name).write_text(text)
