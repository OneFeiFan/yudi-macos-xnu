#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Emit one self-contained read-only REC observation, preserving read-cpu's session checks."""
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def compose():
    script = (HERE.parent/'read-cpu.sh').read_text()
    parts = (HERE/'progress.awk').read_text().split('# -- deltas --\n')
    if len(parts)!=2 or any("'" in part for part in parts):
        raise ValueError('review paired awk fragments')
    for old,new in [
        ('function read1(', parts[0]+'function read1('),
        ('        for (i=1; i<ARGC; i++) {\n            split(ARGV[i],t,":")',
         '        irq_sample(p)\n        for (i=1; i<ARGC; i++) {\n            split(ARGV[i],t,":")'),
        ('if [ "$delay" != 0 ]; then sleep "$delay"; fi',
         '''read -r edge1 rest < "$one/proc/uptime" || fail edge1
if [ "$delay" != 0 ]; then sleep "$delay"; fi
read -r edge2 rest < "$two/proc/uptime" || fail edge2'''),
        (''' "$second" | awk '\nfunction intersects(''',
         ''' "$second" | awk -v edge1="$edge1" -v edge2="$edge2" -v delay="$delay" '
'''+parts[1]+'function intersects('),
        ('    if(bad) exit 2','    if(!irq_report()) exit 2')
    ]:
        if script.count(old)!=1:
            raise ValueError('read-cpu.sh changed; review projection')
        script = script.replace(old,new)
    return script


if __name__=='__main__':
    sys.stdout.write(compose())
