#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link the deployed display bridge with trackpad scrolling.

The same recipe as power-wake/stage.py, whose source and checks stay as they
are: battery and wake-up support first, then bridge.patch. No device access.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
POWER = HERE.parent/'power-wake/stage.py'


def scroll(folder):
    """Add the patch to a disposable copy of the bridge sources."""
    subprocess.run(['patch', '--batch', '--forward', '--fuzz=0', '-s', '-p1', '-i', HERE/'bridge.patch'], cwd=folder, check=True)
    shutil.copyfile(HERE/'bridge-scroll.h', folder/'bridge-scroll.h')


def recipe():
    text = POWER.read_text()
    for old, new in (
            ("    (copied/src).write_text(body)\n", "    (copied/src).write_text(body)\n    SCROLL(copied)\n"),
            ("            elif p.name==src:\n", "            elif p.name=='bridge-scroll.h':\n                p=SCROLL_HERE/p.name\n            elif p.name==src:\n")):
        if text.count(old) != 1:
            raise ValueError('review power-wake/stage.py: '+old)
        text = text.replace(old, new)
    scope = {'__name__': 'trackpad-bridge', '__file__': str(POWER), 'SCROLL': scroll, 'SCROLL_HERE': HERE}
    exec(compile(text, str(POWER), 'exec'), scope)
    return scope['host']


def build(kit, anland, vulkan, output):
    if ROOT/'out' not in output.parents or output.exists():
        raise ValueError('use a new directory under out/')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as d:
        work = Path(d)
        receipt = recipe()(work, kit, anland, vulkan)
        (work/'power/bridge.json').write_text(json.dumps(dict(receipt, schema='rec-trackpad-bridge-v1', deployed=False),
                                                         indent=2, sort_keys=True)+'\n')
        (work/'power').rename(output)
        print(receipt['bridge'], output/'display-bridge')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kit', 'anland', 'vulkan', 'output'):
        parser.add_argument(name, type=Path)
    build(*(p.resolve() for p in vars(parser.parse_args()).values()))
