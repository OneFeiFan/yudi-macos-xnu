#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Relink the station and scan client. All other objects and audits stay paired."""
from pathlib import Path
import runpy
import sys

HERE = Path(__file__).resolve().parent
QUEUE = HERE.parent/'queue'
PRIOR = runpy.run_path(str(QUEUE/'segments/link.py'))
sha, need = PRIOR['BASE']['sha'], PRIOR['BASE']['need']
FILES = ('link.py', 'stage.py', 'audit.py', 'channel.patch', 'steady.patch', 'guest.patch')
KC = '8adfdacf08a44d597a889d8ce2a34d23e4ea4022985ca1ee382f40838533427a'


def inputs():
    return {**PRIOR['inputs'](), **{'native/'+n: sha(HERE/n) for n in FILES}}


def recipe():
    """channels/link.py with one more object that is allowed to differ."""
    text = (QUEUE/'channels/link.py').read_text()
    old = "=={'station-probe.o'} and"
    need(text.count(old) == 1, 'review the shared link recipe')
    # Keep HERE at queue/channels for the shared reporter, logger and
    # association audits. Only the stage and its local audit are native.
    for name in ('stage.py', 'audit.py'):
        src = f"HERE/'{name}'"
        need(text.count(src) == 1, 'review the shared link path: '+name)
        text = text.replace(src, f"NATIVE/'{name}'")
    scope = {'__name__': 'native-link', '__file__': str(QUEUE/'channels/link.py'), 'NATIVE': HERE}
    exec(compile(text.replace(old, "=={'station-probe.o','scan-client.o'} and"), 'native-link', 'exec'), scope)
    return scope


def link(*paths):
    previous = paths[9]
    lock = PRIOR['BASE']['ROUTE']['read'](previous.parent/'desktop.lock.json')
    need(lock['kc_sha256'] == KC and lock['receipt_sha256'] == sha(previous/'menu.json'), 'expected the split-scan desktop')
    scope = recipe()
    scope.update(CARD=PRIOR, inputs=inputs, PREVIOUS_KC=KC, PREVIOUS_MENU=lock['receipt_sha256'])
    scope['link'](*paths)


if __name__ == '__main__':
    if len(sys.argv) != 12 or Path(sys.argv[-1]).is_symlink():
        raise SystemExit('link.py kit stock tree net pen route power control app previous output')
    link(*(Path(p).resolve() for p in sys.argv[1:]))
