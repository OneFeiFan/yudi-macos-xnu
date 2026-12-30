# SPDX-License-Identifier: MIT
"""REC helpers: tuning, session record, memory levels and disk growth, in a VM.

Real: yudi.sh under mksh, yudi-host, erofs vendor partition, a 100 GB sparse
data disk, the launcher's memory guard and identity check. With
YUDI_DEVICE_TREE set to a checkout of device_xiaomi_yudi also its selection
and launch scripts. With YUDI_VENDOR_SCRIPT set to the tablet's
init.kernel.post_boot-cape.sh also that one, which is not redistributed here.
Not real: the kernel nodes, ARM64, macOS.

  apt install qemu-system-x86 mksh busybox-static zstd erofs-utils e2fsprogs
  sudo YUDI_DEVICE_TREE=... python3 -IB tests/test_rec_tools.py
"""
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess as sp
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT/'tests/rec_tools_vm'
CACHE = Path(os.environ.get('YUDI_TOOLS_VM', ROOT/'out/rec-tools-vm'))
NEED = ('qemu-system-x86_64', 'mksh', 'busybox', 'zstd', 'go', 'cpio', 'mkfs.erofs', 'mkfs.ext4')
MODULES = 'netfs 9pnet 9pnet_virtio 9p overlay libcrc32c erofs'.split()
READY = os.geteuid() == 0 and platform.machine() == 'x86_64' and all(map(shutil.which, NEED))
# What the tests check of the vendor's file, when the original is not at hand.
SCRIPT = '''cpu=/sys/devices/system/cpu
for n in 0 4 7; do
    echo 2 > $cpu/cpu$n/core_ctl/min_cpus; echo 1 > $cpu/cpu$n/core_ctl/enable
    echo walt > $cpu/cpufreq/policy$n/scaling_governor; echo 0 > $cpu/cpufreq/policy$n/walt/up_rate_limit_us
done
for d in $cpu/bus_dcvs/*; do cat $d/hw_min_freq > $d/boost_freq; done
for d in $cpu/bus_dcvs/DDR/*bwmon-ddr; do echo 4 > $d/sample_ms; done
echo missing > /sys/there/is/no/such/node
setprop vendor.post_boot.parsed 1
'''


def sh(command, cwd=None):
    r = sp.run(['sh', '-ec', command], cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(command+'\n'+(r.stdout+r.stderr)[-3000:])
    return r.stdout


def kernel():
    root = CACHE/'kernel'
    if not root.exists():
        version = re.search(r'linux-image-(\S+-generic)', sh('apt-cache depends linux-image-generic'))[1]
        part = CACHE/'kernel.part'
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir(parents=True)
        sh('apt-get download '+' '.join(f'linux-{p}-{version}' for p in ('image-unsigned', 'modules', 'modules-extra')), part)
        sh('for f in *.deb; do dpkg-deb -x $f .; rm $f; done', part)
        part.rename(root)
    return root, next((root/'lib/modules').iterdir()).name


def probe():
    """The identity line and the memory guard as the launcher carries them."""
    text = (ROOT/'tools/device-launch/boot-probe.sh').read_text()
    identity = next(l for l in text.splitlines() if '@DISK_ID@' in l)
    guard = (ROOT/'tools/boot-menu/rec-tools/host/testdata/memory-guard.sh').read_text()
    return ('#!/system/bin/sh\nset -eu\nfail() { echo "$*" >&2; exit 1; }\ndisk=$(cat WORK-DISK)\nfree_kb=13000000\nram_min=3072\n'
            +identity+'\n'+guard+'\n')


def build():
    CACHE.mkdir(parents=True, exist_ok=True)
    root, version = kernel()
    work = CACHE/'build'
    shutil.rmtree(work, ignore_errors=True)
    (work/'vendor/bin').mkdir(parents=True)
    script = os.environ.get('YUDI_VENDOR_SCRIPT')
    (work/'vendor/bin/init.kernel.post_boot-cape.sh').write_text(Path(script).read_text() if script else SCRIPT)
    sh(f'mkfs.erofs {work}/vendor.img {work}/vendor; truncate -s 100G {work}/data.img; mkfs.ext4 -q -E lazy_itable_init=1 {work}/data.img')
    sh(f'{sys.executable} -IB {ROOT}/tools/boot-menu/rec-tools/pack.py {work}/yudi-tools --arch amd64')
    (work/'boot-probe.in').write_text(probe())
    if 'YUDI_DEVICE_TREE' in os.environ:
        shutil.copytree(Path(os.environ['YUDI_DEVICE_TREE'])/'macos/ramdisk/system/bin', work/'device')
    ird = work/'initrd'
    for d in ('bin', 'proc', 'dev', 'host', 'rw', 'new', 'mods'):
        (ird/d).mkdir(parents=True)
    shutil.copy(shutil.which('busybox'), ird/'bin/busybox')
    for m in MODULES:
        f = next((root/'lib/modules'/version/'kernel').rglob(m+'.ko.zst'))
        sh(f'zstd -dqf {f} -o {ird}/mods/{m}.ko')
    shutil.copy(HERE/'init', ird)
    (ird/'init').chmod(0o755)
    sh(f'find . | cpio -o -H newc --quiet | gzip -1 > {work}/initrd.gz', ird)
    return work, root/f'boot/vmlinuz-{version}'


@unittest.skipUnless(READY, 'needs root, x86-64 and '+', '.join(NEED))
class RecTools(unittest.TestCase):
    def test_vm(self):
        work, image = build()
        drive = lambda n: ['-drive', f'file={work}/{n}.img,format=raw,if=virtio']
        r = sp.run(['qemu-system-x86_64', '-M', 'q35', '-cpu', 'max', '-accel', 'tcg,thread=single', '-m', '1400', '-nographic',
                    '-no-reboot', '-net', 'none', '-kernel', image, '-initrd', work/'initrd.gz', *drive('vendor'), *drive('data'),
                    '-device', 'virtio-rng-pci', '-virtfs',
                    'local,path=/,mount_tag=host,security_model=none,readonly=on,multidevs=remap', '-append',
                    f'console=ttyS0 quiet loglevel=3 panic=1 mitigations=off random.trust_cpu=on yudi.test={HERE}/inside.py '
                    f'yudi.build={work} yudi.only={os.environ.get("YUDI_TOOLS_ONLY", "")}'],
                   stdin=sp.DEVNULL, capture_output=True, timeout=600)
        text = r.stdout.decode(errors='replace').replace('\r', '')
        (CACHE/'last.log').write_text(text)
        (work/'data.img').unlink()
        print('\n'.join(l for l in text.splitlines() if re.search(r'\.\.\.|^OK|^Ran|^FAIL', l)))
        self.assertIn('VM_EXIT 0', text, text[-6000:])


if __name__ == '__main__':
    unittest.main()
