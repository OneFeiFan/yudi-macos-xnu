#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The sources of the kext in one directory: this one's and TurnipMetal's kernel core.

usage: stage.py TURNIPMETAL NEW_DIR
Then, in the kernel tree, scripts/build-native-kext.py YudiGpu NEW_DIR/*.cpp -I NEW_DIR
"""
from pathlib import Path
import shutil
import sys

HERE = Path(__file__).resolve().parent
CORE = ('GpuDevice.cpp', 'GpuMemory.cpp', 'GpuResidency.cpp', 'GpuScheduler.cpp', 'GpuSurfaceCache.cpp', 'GpuUserClient.cpp', 'GpuWindows.cpp')
OURS = ('GpuSpace.h', 'GpuSpace.cpp', 'GpuCache.cpp', 'KgslPort.h', 'KgslPort.cpp', 'KgslRings.h', 'KgslRings.cpp', 'YudiGpu.cpp')
# All of the CPU's mappings are write-back: the GPU snoops them, and no page of the hosted kernel changes its kind.
EXACT = {
    'GpuMemory.cpp': [('kIOMemoryPageable|kIOMemoryPurgeable|\n        (cached?0:kIOMapWriteCombineCache);', 'kIOMemoryPageable|kIOMemoryPurgeable;\n    (void)cached;')],
    'GpuUserClient.cpp': [('kIOMapAnywhere|(cached?0:kIOMapWriteCombineCache));', 'kIOMapAnywhere);\n    (void)cached;')],
}


def stage(turnip, out):
    out.mkdir(parents=True)
    kernel = turnip/'kernel'
    for source in [kernel/n for n in CORE]+[h for h in kernel.glob('*.h') if h.name not in OURS]+[HERE/n for n in OURS]:
        text = source.read_text()
        for old, new in EXACT.get(source.name, []):
            if text.count(old) != 1:
                raise SystemExit(f'review {source.name}: {old}')
            text = text.replace(old, new)
        (out/source.name).write_text(text.replace('"../wire.h"', '"wire.h"').replace('"../gpu_abi.h"', '"gpu_abi.h"'))
    shutil.copy(HERE.parent/'wire.h', out)
    shutil.copy(turnip/'gpu_abi.h', out)
    for name in ('ArmSmmu4K.h', 'ArmSmmu4KPaged.h'):           # its constants, not its tables
        shutil.copy(kernel/'ArmSmmu4K'/name, out)


if __name__ == '__main__':
    stage(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
