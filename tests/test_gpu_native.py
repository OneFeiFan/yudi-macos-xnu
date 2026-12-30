# SPDX-License-Identifier: MIT
"""The native GPU path end to end, in a VM.

Real: the kext's address space and rings, yudi-gpu and yudi_gpu.ko:
lending guest pages, doorbell, fences and the interrupt. Not real:
macOS, ARM64, and KGSL with its GPU, which kgsl.c stands in for by the rules
of the tablet's own msm_kgsl.ko. Needs root on
x86-64 Ubuntu 24.04 and TURNIPMETAL, a checkout of 9800a18.

  sudo TURNIPMETAL=/path python3 -IB tests/test_gpu_native.py
"""
import os
from pathlib import Path
import platform
import runpy
import shutil
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GPU = ROOT/'tools/gpu-native'
HERE = ROOT/'tests/gpu_native_vm'
T = os.environ.get('TURNIPMETAL')
READY = T and os.geteuid() == 0 and platform.machine() == 'x86_64' and all(map(shutil.which, ('qemu-system-x86_64', 'busybox', 'cpio', 'g++')))


@unittest.skipUnless(READY, 'needs root, x86-64, QEMU and TURNIPMETAL')
class NativeGpu(unittest.TestCase):
    def test_end_to_end(self):
        wifi = runpy.run_path(str(ROOT/'tests/test_rec_wifi_native.py'))
        root, version = wifi['kernel']()
        sh = wifi['sh']
        with tempfile.TemporaryDirectory() as d:
            work = Path(d)
            ko, src, ird = work/'ko', work/'src', work/'ird'
            for p in (ko, src, ird/'bin', ird/'proc', ird/'sys', ird/'dev'):
                p.mkdir(parents=True)
            for f in (*HERE.glob('*.c'), HERE/'guest-ioctl.h', GPU/'host/yudi_gpu.c', GPU/'host/gpu-ioctl.h', GPU/'host/gpu-link.h', GPU/'wire.h',
                      ROOT/'source/graphics/host/kgsl/msm_kgsl.h'):
                shutil.copy(f, ko)
            (ko/'Makefile').write_text('obj-m := xnu.o kgsl.o yudi_gpu.o\nccflags-y := -Wall -Werror\n')
            sh(f'make -C {root}/usr/src/linux-headers-{version} M={ko} modules')
            for f in (*(GPU/'guest').glob('GpuSpace.*'), *(GPU/'guest').glob('Kgsl*'), GPU/'wire.h', *(Path(T)/'kernel').glob('*.h')):
                if not (f.name == 'GpuSpace.h' and f.parent.name == 'kernel'):
                    (src/f.name).write_text(f.read_text().replace('"../wire.h"', '"wire.h"').replace('"../gpu_abi.h"', f'"{T}/gpu_abi.h"'))
            for h in ('IOKit/IOTypes.h', 'IOKit/IOReturn.h', 'IOKit/IOLib.h'):
                (src/h).parent.mkdir(exist_ok=True)
                (src/h).write_text('#include "GpuHost.h"\n')
            sh(f'g++ -std=c++23 -O2 -static -pthread -DGPU_HOST_TEST -Wall -Wextra -Werror -isystem {src} -I{T}/tests/kernel -I{T}/kernel/ArmSmmu4K '
               f'-I{HERE} {HERE}/guest.cpp {src}/*.cpp {T}/tests/kernel/HostSched.cpp -o {ird}/guest')
            sh(f'gcc -O2 -static -Wall -Wextra -Werror {GPU}/host/main.c {GPU}/host/serve.c -o {ird}/yudi-gpu')
            sh(f'gcc -O2 -static -Wall -Wextra -Werror {GPU}/host/probe.c {GPU}/host/serve.c -o {ird}/yudi-gpu-probe')
            for f in ('xnu.ko', 'kgsl.ko', 'yudi_gpu.ko'):
                shutil.copy(ko/f, ird)
            shutil.copy(shutil.which('busybox'), ird/'bin/busybox')
            shutil.copy(HERE/'init', ird/'init')
            (ird/'init').chmod(0o755)
            sh(f'find . | cpio -o -H newc --quiet | gzip -1 > {work}/initrd.gz', ird)
            r = sp.run(['qemu-system-x86_64', '-M', 'q35', '-cpu', 'max', '-accel', 'tcg,thread=multi', '-smp', os.environ.get('YUDI_SMP', '4'), '-m', '600', '-nographic', '-no-reboot',
                        '-net', 'none', '-kernel', root/f'boot/vmlinuz-{version}', '-initrd', work/'initrd.gz', '-append',
                        'console=ttyS0 quiet loglevel=3 panic=1 mitigations=off'], stdin=sp.DEVNULL, capture_output=True, timeout=int(os.environ.get('YUDI_LIMIT', '600')))
        text = r.stdout.decode(errors='replace').replace('\r', '')
        print(text[text.find('space'):])
        self.assertIn('VM_EXIT 0', text, text[-4000:])
        for word in ('PROBE_OK', 'PROBE_REFUSED'):
            self.assertIn(word, text)


if __name__ == '__main__':
    unittest.main()
