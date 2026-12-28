# SPDX-License-Identifier: MIT
"""Project a single controller startup-order fix onto the existing native menu KC."""
from hashlib import sha256
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
PARENT = runpy.run_path(str(HERE.parent / 'next/stage.py'))
PINS = {
    'controller-probe.cpp':'27c60079636b8b441730b19dc9e6153088d0ea8c2d2200e7ef25dc5df5b8901d',
    'queue-capture.inc':'21192039eca2ccba89c690a2893c1f96ff7836ccaacbb5994a0e3c19b71600a2',
    'queue-owner.inc':'0c8be04a6b39811fdbc03e7a06bf62e0a27076071fbc39403275f7aa67f97935',
}


def stage(output, before=False):
    wifi = PARENT['stage'](output)
    for name, pin in PINS.items():
        if sha256((wifi/name).read_bytes()).hexdigest() != pin:
            raise ValueError('recheck controller startup: '+name)
    if not before:
        PARENT['edit'](wifi/'controller-probe.cpp',
                       '        yw_bound_radio(&identity, &radio) != YW_READY || !logger.start(this,',
                       '''        yw_bound_radio(&identity, &radio) != YW_READY)
        return false;
    // CoreCapture attaches a timer to the provider workloop inside startPipe().
    // The family will call createWorkQueue again. Return the same owned queue.
    if (!createWorkQueue() || getWorkLoop() != work.get()) return false;
    if (!logger.start(this,''')
    return wifi
