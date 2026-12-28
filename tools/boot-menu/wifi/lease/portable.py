#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project a 32-bit-shell safe DHCP lifetime check on the pinned hook."""
from hashlib import sha256
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
OLD='b5f278d1ee6c9b5d6dbff0369a00d3b92e8a47d6e6f65857a0dc8ae2eace9be2'
TIME=r'''        # Android mksh's test and arithmetic are signed 32 bit. DHCP
        # lifetime is uint32. Validate syntax before passing numbers to awk.
        uint "${lease:-}" || exit 2
        end=$("$bb" awk -v t="$now" -v n="$lease" 'BEGIN {
            if (n+0 < 2 || n+0 > 4294967295) exit 1
            printf "%.0f\n", t+n
        }') || exit 2'''
FUTURE='''            test "$key" = "$id" && uint "$expires" &&
            "$bb" awk -v t="$now" -v e="$expires" 'BEGIN { exit !(t+0 < e+0) }' &&
            current || exit 4'''


def project(src):
    if sha256(src).hexdigest()!=OLD:
        raise ValueError('unreviewed managed lease hook')
    s=src.decode()
    # BusyBox ip -o may attach the escaped physical line break to the
    # label. Never accept a prefix or remove a different interface's lease.
    for old,new in [
        ('if($i==t)tag=1','if($i==t || ($i==(t sprintf("%c",92)) && $(i+1)=="valid_lft"))tag=1'),
        ('''        uint "${lease:-}" && test "$lease" -ge 2 && test "$lease" -le 4294967295 || exit 2
        end=$((now+lease))''', TIME),
        ('''            test "$key" = "$id" && uint "$expires" && test "$now" -lt "$expires" && current || exit 4''',FUTURE)]:
        if s.count(old)!=1:
            raise ValueError('unexpected lifetime check')
        s=s.replace(old,new)
    return s.encode()


if __name__=='__main__':
    sys.stdout.buffer.write(project((HERE/'hook.sh').read_bytes()))
