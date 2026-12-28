#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the verified card to channels transition using the same private fixture."""
from pathlib import Path
import runpy
import sys

ROOT = Path(__file__).resolve().parents[1]


if __name__ == '__main__':
    if not __debug__ or len(sys.argv) != 3:
        raise SystemExit('test_rec_wifi_bsd_channels_transition.py card-candidate channels-candidate')
    check = runpy.run_path(str(ROOT/'tests/test_rec_wifi_bsd_transition.py'))['check']
    check.__globals__['T'] = runpy.run_path(str(ROOT/'tools/boot-menu/wifi/queue/channels/transition.py'))
    check(*(Path(p).resolve(strict=True) for p in sys.argv[1:]))
