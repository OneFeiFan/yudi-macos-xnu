# SPDX-License-Identifier: MIT
"""The Android folder as macOS will use it, in a VM.

Real: yudi-host's NFS service, f2fs with Android's case folding, the projected
xnu-net with libslirp, DHCP, and Linux's NFSv3 client in its own network
namespace. Not real: macOS and its NFS client, ARM64.

  apt install qemu-system-x86 mksh busybox-static zstd f2fs-tools nfs-common ethtool libslirp-dev pkg-config gcc
  sudo python3 -IB tests/test_rec_share.py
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
HERE = ROOT/'tests/rec_share_vm'
CACHE = Path(os.environ.get('YUDI_SHARE_VM', ROOT/'out/rec-share-vm'))
NEED = ('qemu-system-x86_64', 'mksh', 'busybox', 'zstd', 'go', 'cpio', 'mkfs.f2fs', 'mount.nfs', 'ethtool', 'gcc', 'pkg-config')
MODULES = ('netfs 9pnet 9pnet_virtio 9p overlay crc32_generic lz4_compress lz4hc_compress f2fs veth sunrpc grace lockd nfs_acl nfs nfsv3').split()
READY = os.geteuid() == 0 and platform.machine() == 'x86_64' and all(map(shutil.which, NEED))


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


def build():
    CACHE.mkdir(parents=True, exist_ok=True)
    root, version = kernel()
    work = CACHE/'build'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    sh(f'{sys.executable} -IB {ROOT}/tools/boot-menu/rec-tools/pack.py {work}/tools --arch amd64; mv {work}/tools/yudi-host {work}/')
    sh(f'{sys.executable} -IB {ROOT}/tools/boot-menu/share/stage.py {work}/net')
    sh(f'cc -O2 -Wall -Wextra -Wno-unused-parameter -Werror -DYUDI_REC_RESOLVER -DYUDI_WIFI_ROUTE=1 -I{work}/net '
       f'-I{ROOT}/tools/boot-menu/files $(pkg-config --cflags slirp) {work}/net/xnu_net.c -o {work}/xnu-net $(pkg-config --libs slirp)')
    sh(f'truncate -s 6G {work}/data.img; mkfs.f2fs -q -O casefold,encrypt,extra_attr,project_quota -C utf8 {work}/data.img')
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
class SharedFolder(unittest.TestCase):
    def test_vm(self):
        work, image = build()
        log = CACHE/'last.log'  # readable while it runs
        with log.open('wb') as f:
            sp.run(['qemu-system-x86_64', '-M', 'q35', '-cpu', 'max', '-accel', 'tcg,thread=single', '-m', '1400', '-nographic',
                    '-no-reboot', '-net', 'none', '-kernel', image, '-initrd', work/'initrd.gz',
                    '-drive', f'file={work}/data.img,format=raw,if=virtio', '-device', 'virtio-rng-pci', '-virtfs',
                    'local,path=/,mount_tag=host,security_model=none,readonly=on,multidevs=remap', '-append',
                    f'console=ttyS0 quiet loglevel=3 panic=1 mitigations=off random.trust_cpu=on yudi.test={HERE}/inside.py '
                    f'yudi.build={work} yudi.only={os.environ.get("YUDI_SHARE_ONLY", "")}'],
                   stdin=sp.DEVNULL, stdout=f, stderr=sp.STDOUT, timeout=900)
        text = log.read_bytes().decode(errors='replace').replace('\r', '')
        (work/'data.img').unlink()
        print('\n'.join(l for l in text.splitlines() if re.search(r'\.\.\.|^OK|^Ran|^FAIL|^  \d', l)))
        self.assertIn('VM_EXIT 0', text, text[-6000:])


if __name__ == '__main__':
    unittest.main()
