# SPDX-License-Identifier: MIT
"""What the native GPU path changes in the kernel collection. Used by the pair.py of the native Wi-Fi station with --gpu.

The kernel's machine_routines_common.c gets options/host-events.patch. YudiGpu takes the place of XnuCpuMetal and XnuDrm:
one accelerator, and the one class of the name that the sandbox lets programs open. The plug-in for the desktop must be
TurnipMetal then.
"""
from hashlib import sha256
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


DISPLAY = 'XnuDisplay'
KEXTS = ROOT/'source/xnulinux/kexts'
SCREEN = KEXTS/DISPLAY
SPEC = SCREEN/'XnuDisplay.json'


def display_inputs():
    deps = [SPEC, SCREEN/'XnuDisplay.cpp', *sorted(SCREEN.glob('*.h')), KEXTS/'scanout-fingerprint.h']
    inputs = {p.relative_to(KEXTS).as_posix(): sha256(p.read_bytes()).hexdigest() for p in deps}
    for name in ('ScanoutProbe.h', 'YudiGpu.cpp', 'KgslRings.cpp', 'KgslRings.h', 'stage.py'):
        inputs['YudiGpu/'+name] = sha256((GUEST/name).read_bytes()).hexdigest()
    return inputs


def build_display(original, builder, work):
    """Replace the installer's frozen object at the final native link only."""
    spec = json.loads(SPEC.read_bytes())
    if json.loads(Path(original).read_bytes()) != spec:
        raise ValueError('review the XnuDisplay bundle definition')
    inputs = display_inputs()
    sp.run([sys.executable, '-B', builder, DISPLAY, SCREEN/'XnuDisplay.cpp', '-D', 'YUDI_NATIVE_SCANOUT=1',
            '-I', work/'include', '--obj', 'k27-obj'], cwd=work, check=True, stdout=sys.stderr)
    manifest = work/spec['objects']
    obj = manifest.with_name('XnuDisplay.o')
    if (json.loads(manifest.read_bytes()) != [str(obj)] or not obj.is_file()
            or obj.is_symlink() or not obj.stat().st_size or display_inputs() != inputs):
        raise ValueError('unexpected display build inputs or output')
    spec['libraries'][PREFIX+NEW] = '1.0.0'
    spec['objects'] = str(manifest)
    path = work/'XnuDisplay.json'
    path.write_text(json.dumps(spec, indent=2)+'\n')
    return path, dict(inputs=inputs, object=sha256(obj.read_bytes()).hexdigest())


def drivers(paths, turnip, work, tree, net):
    """The collection's native drivers with YudiGpu, compiled as the others are."""
    if {Path(p).stem for p in paths} & set(OLD) != set(OLD):
        raise ValueError('not the collection this is for')
    displays = [p for p in paths if Path(p).stem == DISPLAY]
    if len(displays) != 1:
        raise ValueError('expected one XnuDisplay')
    work.mkdir()
    builder = runpy.run_path(str(ROOT/'tools/boot-menu/wifi/controller-abi.py'))['sdk'](tree, net, work)
    inputs = display_inputs()
    sources = work/'sources'
    runpy.run_path(str(GUEST/'stage.py'))['stage'](Path(turnip), sources)
    sp.run([sys.executable, '-B', builder, NEW, *sorted(sources.glob('*.cpp')), '-I', sources, '-I', work/'include', '--obj', 'k27-obj'],
           cwd=work, check=True, stdout=sys.stderr)
    spec = json.loads((GUEST/'YudiGpu.json').read_text())
    spec['objects'] = str(work/spec['objects'])
    target = work/(NEW+'.json')
    target.write_text(json.dumps(spec, indent=2)+'\n')
    display, receipt = build_display(displays[0], builder, work)
    if receipt['inputs'] != inputs:
        raise ValueError('scanout inputs changed while building YudiGpu')
    selected = [display if p == displays[0] else p for p in paths if Path(p).stem not in OLD]
    # Native imports resolve from earlier entries. Keep all other drivers in order.
    selected.insert(selected.index(display), target)
    return selected, receipt


def entries(names):
    return set(names)-{PREFIX+n for n in OLD} | {PREFIX+NEW}


def expect(verify):
    """The collection's checker, told of the change."""
    known = verify.__globals__['DRIVERS']
    verify.__globals__['DRIVERS'] = tuple(n for n in known if n not in OLD+(NEW,))+(NEW,)
    return verify
