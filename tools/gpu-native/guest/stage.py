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


# Apply the same writer tracking to the pinned GPU core and its host model.
# Under GpuDevice::lock_, number every write when it enters the scheduler.
# Queue-local values alone can repeat when a producer changes queues.
WRITER = {
    'GpuDevice.h': [
        ('    GpuMoment written;', '''    // Admission is serialized by lock_. Display retirement need not take it.
    unsigned panel_lease=0; // 0 free, 1 scanning, 2 scanning with a writer waiting
    bool panelBlocksWrite() {
        if(!__atomic_load_n(&panel_lease,__ATOMIC_ACQUIRE))return false;
        unsigned held=1;
        return __atomic_compare_exchange_n(&panel_lease,&held,2,false,__ATOMIC_ACQ_REL,
                                            __ATOMIC_ACQUIRE) || held==2;
    }
    uint32_t panel_seq=0;\n    uint64_t scanout_stamp=0;\n    GpuMoment written;'''),
        ('    GpuMutex pages_,lock_;',
         '    friend struct YudiScanoutProbe;\n    uint64_t scanout_sequence_=0;\n    GpuMutex pages_,lock_;')],
    'GpuDevice.cpp': [
        ('written={job->queue,job->value};',
         'written={job->queue,job->value};\n                job->surface()[i]->scanout_stamp=++scanout_sequence_;\n                job->surface()[i]->panel_seq=0;')],
    'GpuScheduler.cpp': [
        ('    job->queue->promised[on]=job->value;', '''    // Under the device lock. A newer writer may already be queued.
    if(on==GpuRings::Desktop && !job->skipped)for(unsigned i=0;i<job->writes;++i) {
        auto *s=job->surface()[i];
        if(s->written.timeline==job->queue && s->written.value==job->value)
            s->panel_seq=job->seq;
    }
    job->queue->promised[on]=job->value;'''),
        ('    unsigned ring=job->desktop?', '''    // Defer only writers of the exact displayed IOSurface. Never wait
    // in submit(), or hold other queues behind this one's display fence.
    if(!job->skipped)for(unsigned i=0;i<job->writes;++i)
        if(job->surface()[i]->panelBlocksWrite())return NotYet;
    unsigned ring=job->desktop?''')],
    'GpuResidency.cpp': [
        ('            if(s->jobs)continue;',
         '            if(s->jobs || __atomic_load_n(&s->panel_lease,__ATOMIC_ACQUIRE))continue;')],
    'GpuPlatform.h': [
        ('    void lock() {IOLockLock(lock_);}', '    bool tryLock() {return IOLockTryLock(lock_);}\n    void lock() {IOLockLock(lock_);}'),
        ('    void lock() {m_.lock();}', '    bool tryLock() {return m_.try_lock();}\n    void lock() {m_.lock();}')],
}


def writer(out):
    for name, edits in WRITER.items():
        src = out/name
        text = src.read_text()
        for old, new in edits:
            if text.count(old) != 1:
                raise ValueError('review surface writer in '+name)
            text = text.replace(old, new)
        src.write_text(text)
    shutil.copyfile(HERE/'ScanoutProbe.h', out/'ScanoutProbe.h')
    shutil.copyfile(HERE.parents[2]/'source/xnulinux/kexts/XnuDisplay/ScanoutWriter.h', out/'ScanoutWriter.h')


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
    writer(out)
    shutil.copy(HERE.parent/'wire.h', out)
    shutil.copy(turnip/'gpu_abi.h', out)
    for name in ('ArmSmmu4K.h', 'ArmSmmu4KPaged.h'):           # its constants, not its tables
        shutil.copy(kernel/'ArmSmmu4K'/name, out)


if __name__ == '__main__':
    stage(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
