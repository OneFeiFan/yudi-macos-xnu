# SPDX-License-Identifier: MIT
from pathlib import Path
import runpy


def check(parser,stock,linked):
    base=Path(__file__).resolve().parent.parent
    runpy.run_path(str(base/'address/audit.py'))['check'](parser,stock,linked)
    if b'YudiWifi: association rows=' not in linked.data:
        raise ValueError('missing segmented scan selection')
