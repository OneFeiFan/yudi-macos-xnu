# SPDX-License-Identifier: MIT
"""What the native GPU path changes in the kernel collection. Used by the pair.py of the native Wi-Fi station with --gpu.

The kernel's machine_routines_common.c gets options/host-events.patch. YudiGpu takes the place of XnuCpuMetal and XnuDrm:
one accelerator, and the one class of the name that the sandbox lets programs open. The plug-in for the desktop must be
TurnipMetal then.
"""
import json
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
GUEST = HERE.parent/'guest'
UNIT = Path('osfmk/arm/machine_routines_common.c')
PATCH = ROOT/'source/xnulinux/xnu-patches/options/host-events.patch'
PREFIX = 'org.xnulinux.driver.'
OLD, NEW = ('XnuCpuMetal', 'XnuDrm'), 'YudiGpu'


def unit(source, overlay, apply):
    """The changed kernel file, below overlay."""
    (overlay/UNIT).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source/UNIT, overlay/UNIT)
    apply(overlay, [PATCH])
    return UNIT


def drivers(paths, turnip, work, tree, net):
    """The collection's native drivers with YudiGpu, compiled as the others are."""
    if {Path(p).stem for p in paths} & set(OLD) != set(OLD):
        raise ValueError('not the collection this is for')
    work.mkdir()
    builder = runpy.run_path(str(ROOT/'tools/boot-menu/wifi/controller-abi.py'))['sdk'](tree, net, work)
    sources = work/'sources'
    runpy.run_path(str(GUEST/'stage.py'))['stage'](Path(turnip), sources)
    sp.run([sys.executable, '-B', builder, NEW, *sorted(sources.glob('*.cpp')), '-I', sources, '-I', work/'include', '--obj', 'k27-obj'],
           cwd=work, check=True, stdout=sys.stderr)
    spec = json.loads((GUEST/'YudiGpu.json').read_text())
    spec['objects'] = str(work/spec['objects'])
    target = work/(NEW+'.json')
    target.write_text(json.dumps(spec, indent=2)+'\n')
    return [p for p in paths if Path(p).stem not in OLD]+[target]


def entries(names):
    return set(names)-{PREFIX+n for n in OLD} | {PREFIX+NEW}


def expect(verify):
    """The collection's checker, told of the change."""
    known = verify.__globals__['DRIVERS']
    verify.__globals__['DRIVERS'] = tuple(n for n in known if n not in OLD+(NEW,))+(NEW,)
    return verify
