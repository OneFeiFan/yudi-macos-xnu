#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Emit an operator-only host drain for the specific c16a shutdown fault."""
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
LAUNCHER = 'c16a96c61c7306e6a0d33ec4cff3bca9a9ef3af2b74e82f0efeec87194807c74'
REC_SCRIPT = 'cd5defb6f33f5dfa688fbceb536706b5a0dcfc447339a08f904335dec31f6aac'
BASE = '3f9e14d51463d1f8aa13e9221022ac278249fc5540ba29f310c512ed71548719'


def render():
    source = (HERE.parents[2]/'cpu-core/fault-release.sh').read_bytes()
    if sha256(source).hexdigest() != '9f31a9a8ae9cdb14dc2866200fd700fabe57095a0ee3ed010e5e5502f6328f3d':
        raise ValueError('review host release changes')
    text = source.decode()
    # Keep the original ownership, loader, panic, loan and disk checks.
    # This release must also prove its KC, the shutdown path and the previous supervisor's exit.
    extra = r'''    checkhash "$kit/start.sh" "$digest"
    checkhash "$kit/firmware/kc.bin" 98ab5934c368bbf1e92595c4f9a7f08eb733196309bba51d9e740bdac95eb22d
    checkhash /sys/kernel/notes 703247631b40f38c0b24b02205d59e87ccf91525b0fc2899a33dbe8d43beaa01
    grep -Fxq 'YUDI_FIT_PAIR_OK slot=_a kernel=d8e7b436b46c6ff9431ad659a8381da7a6d2c6a7 boot=691f9d1764982f96 module=dcc64878e61efb98' "$b.boot.log" || die host_pair
    supervisor=$(cat "$b.insmod.supervisor.pid")
    number "$supervisor" && [ ! -e "/proc/$supervisor" ] && [ ! -e "/proc/$pid" ] &&
        grep -Fq "event=supervisor_start pid=$supervisor boot_id=$boot" "$b.insmod.status" || die supervisor
    grep -Fxq 'enabled=1 stopped=1 seq=0 pages=0 owner=0 wait_mask=0 failed=0 grants=0 bytes=0 begins=0 sync_fd=0 completed=0 returned=0' "$m/parameters/fki_loan_status" || die loans
'''
    marker = 'guard() {\n'
    if text.count(marker) != 1 or text.count(BASE) != 1:
        raise ValueError('unexpected ownership checks')
    text = text.replace(BASE, REC_SCRIPT + '\n[ "$digest" = ' + LAUNCHER + ' ] || die version')
    text = text.replace(marker, marker + extra)
    return text.replace('marks && /fki: xnu: XNU panic:/ { if (++n!=1) bad=1 }',
                        r'''marks && /fki: xnu\] unmount\(0\) \/System\/Volumes\/Data$/ { if (n) bad=1; data=1 }
marks && /fki: xnu: XNU panic:/ { if (!data || ++n!=1) bad=1 }
marks && /fki:  initproc exited -- exit reason namespace 2 subcode 0xa / { if (n!=1 || ++init!=1) bad=1 }''').replace(
        'END {exit (bad || n!=3)}','END {exit (bad || n!=3 || init!=1)}')


if __name__ == '__main__':
    sys.stdout.write(render())
