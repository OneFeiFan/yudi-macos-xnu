#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project the stopped-guest drainer for a fault BEFORE desktop start on 710b9aac."""
from hashlib import sha256
from pathlib import Path
import sys

original = Path(__file__).resolve().parent.parent/'cpu-core/fault-release.sh'
text = original.read_text()
if sha256(text.encode()).hexdigest() != '9f31a9a8ae9cdb14dc2866200fd700fabe57095a0ee3ed010e5e5502f6328f3d':
    raise SystemExit('wrong operator helper')


def change(old, replacement):
    global text
    if text.count(old)!=1:
        raise SystemExit('unexpected drainer')
    text=text.replace(old,replacement)


change('checkhash /system/bin/yudi-recovery.sh 3f9e14d51463d1f8aa13e9221022ac278249fc5540ba29f310c512ed71548719',
       '''checkhash /system/bin/yudi-recovery.sh 786e52c1e0a61cf0aae0dd74c5cca0cff4b9af6a7cfc2dcb2f0b968d10b93c99
[ "$digest" = 710b9aac16e6eaa88a93775f1b760ecde04a64bfab18d4614c76cfe77dbafc6f ] || die release
checkhash /sys/kernel/notes 703247631b40f38c0b24b02205d59e87ccf91525b0fc2899a33dbe8d43beaa01''')
change('marks && /fki: xnu: XNU panic:/ { if (++n!=1) bad=1 }',
       '''marks && /fki: xnu: XNU panic:/ { bad=1 }
marks && /fki: xnu: XNU took a fault it cannot handle; ending the run/ { if (++n!=1) bad=1 }
marks && /fki: xnu:   pc  0xfffffff009cbcc58/ { if (n!=1 || ++pc!=1) bad=1 }''')
change('END {exit (bad || n!=3)}', 'END {exit (bad || n!=3 || pc!=1)}')
change('    grep -Eq', '''    grep -qx 'YUDI_FIT_PAIR_OK slot=_a kernel=d8e7b436b46c6ff9431ad659a8381da7a6d2c6a7 boot=691f9d1764982f96 module=dcc64878e61efb98' "$b.boot.log" || die host_pair
    grep -q ' grants=0 bytes=0 begins=0 sync_fd=0 completed=0 returned=0' "$m/parameters/fki_loan_status" || die borrowed
    grep -Eq''')
sys.stdout.write(text)
