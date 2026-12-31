# SPDX-License-Identifier: MIT
"""Bluetooth bring-up from boot ROM to pen pressure, in a VM.

Real: yudi-bt, yudi-bt.sh under mksh, bluetoothd 5.72, D-Bus, the kernel's
Bluetooth, uhid and evdev. Not real: the controller (a checked model on a pty,
then btvirt), the peripherals, the touch driver, ARM64. AF_ALG is hidden from
bluetoothd and /etc has no accounts, as on the tablet. Set YUDI_BT_IMAGE to the
image directory of a real bluetooth partition to use its files.

  apt install qemu-system-x86 bluez bluez-test-tools dbus-daemon mksh busybox-static zstd gcc
  sudo python3 -IB tests/test_rec_bluetooth.py
"""
import os
from pathlib import Path
import platform
import re
import shutil
import struct
import subprocess as sp
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT/'tools/boot-menu/bluetooth'
HERE = ROOT/'tests/rec_bt_vm'
CACHE = Path(os.environ.get('YUDI_BT_VM', ROOT/'out/rec-bt-vm'))
NEED = ('qemu-system-x86_64', 'btvirt', 'bluetoothctl', 'dbus-daemon', 'mksh', 'busybox', 'zstd', 'gcc', 'go', 'cpio')
MODULES = ('netfs 9pnet 9pnet_virtio 9p overlay af_alg algif_hash algif_skcipher ecc ecdh_generic cmac bluetooth btbcm btintel '
           'btqca btrtl hci_uart hid hid-generic uhid').split()
READY = os.geteuid() == 0 and platform.machine() == 'x86_64' and all(map(shutil.which, NEED))
NO_ALG = '''#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <sys/socket.h>
int socket(int d,int t,int p){ static int (*real)(int,int,int); if (d==AF_ALG) { errno=EAFNOSUPPORT; return -1; }
 if (!real) real=dlsym(RTLD_NEXT,"socket"); return real(d,t,p); }
'''


def sh(command, cwd=None, **env):
    r = sp.run(['sh', '-ec', command], cwd=cwd, env=dict(os.environ, **env), capture_output=True, text=True)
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
        sh('apt-get download '+' '.join(f'linux-{p}-{version}' for p in ('image-unsigned', 'modules', 'modules-extra', 'headers'))+
           f' linux-headers-{version.removesuffix("-generic")}', part)
        sh('for f in *.deb; do dpkg-deb -x $f .; rm $f; done', part)
        part.rename(root)
    return root, next((root/'lib/modules').iterdir()).name


def firmware(target):
    """Files of the stock layout with made-up contents."""
    if 'YUDI_BT_IMAGE' in os.environ:
        for f in Path(os.environ['YUDI_BT_IMAGE']).glob('hp*'):
            shutil.copy(f, target)
        return
    body = bytearray(os.urandom(146064))
    body[10] = 3  # answers only the last segment
    (target/'hpbtfw21.tlv').write_bytes(struct.pack('<I', len(body) << 8 | 1)+body)
    tag = lambda i, d: struct.pack('<HHII', i, len(d), 0, 0)+d
    for name in ('hpnv21.b8c', 'hpnv21.bin'):
        nvm = (tag(2, bytes.fromhex('ad5a00000000'))+tag(17, bytes.fromhex('151122002e00'))+
               tag(27, bytes.fromhex('01010a28000000ffff0000'))+tag(40, os.urandom(700)))
        (target/name).write_bytes(struct.pack('<I', len(nvm) << 8 | 2)+nvm)


@unittest.skipUnless(READY, 'needs root, x86-64 and '+', '.join(NEED))
class Bluetooth(unittest.TestCase):
    def test_vm(self):
        CACHE.mkdir(parents=True, exist_ok=True)
        root, version = kernel()
        work = CACHE/'build'
        shutil.rmtree(work, ignore_errors=True)
        run = work/'yudi-bt/run'
        run.mkdir(parents=True)
        (work/'firmware').mkdir()
        firmware(work/'firmware')
        sh(f'go vet . && go test . && go build -o {work}/yudi-bt/yudi-bt .', TOOL, CGO_ENABLED='0')
        shutil.copy(TOOL/'yudi-bt.sh', work/'yudi-bt')
        for name in ('bluetoothd', 'bluetoothctl', 'dbus-daemon'):
            (run/name).symlink_to(Path(shutil.which(name)).resolve())
        (work/'noalg.c').write_text(NO_ALG)
        sh('gcc -shared -fPIC noalg.c -o noalg.so -ldl', work)
        (run/'ld-linux-aarch64.so.1').write_text(
            f'#!/bin/sh\nshift 2\ncase "$1" in */bluetoothd) export LD_PRELOAD={work}/noalg.so ;; esac\nexec "$@"\n')
        (run/'ld-linux-aarch64.so.1').chmod(0o755)
        ird = work/'initrd'
        for d in ('bin', 'proc', 'dev', 'host', 'rw', 'new', 'mods'):
            (ird/d).mkdir(parents=True)
        shutil.copy(shutil.which('busybox'), ird/'bin/busybox')
        # The tablet's UART: it sleeps, and drops what arrives then.
        shutil.copytree(HERE/'uart', work/'uart')
        sh(f'make -C {root}/usr/src/linux-headers-{version} M={work}/uart modules', work)
        shutil.copy(work/'uart/hs.ko', ird/'mods')
        for m in MODULES:
            f = next((root/'lib/modules'/version/'kernel').rglob(m+'.ko.zst'))
            sh(f'zstd -dqf {f} -o {ird}/mods/{m}.ko')
        shutil.copy(HERE/'init', ird)
        (ird/'init').chmod(0o755)
        sh(f'find . | cpio -o -H newc --quiet | gzip -1 > {work}/initrd.gz', ird)
        r = sp.run(['qemu-system-x86_64', '-M', 'q35', '-cpu', 'max', '-accel', 'tcg,thread=single', '-m', '1400', '-nographic',
                    '-no-reboot', '-net', 'none', '-kernel', root/f'boot/vmlinuz-{version}', '-initrd', work/'initrd.gz',
                    '-device', 'virtio-rng-pci', '-virtfs',
                    'local,path=/,mount_tag=host,security_model=none,readonly=on,multidevs=remap', '-append',
                    f'console=ttyS0 quiet loglevel=3 panic=1 mitigations=off random.trust_cpu=on yudi.test={HERE}/inside.py '
                    f'yudi.build={work} yudi.only={os.environ.get("YUDI_BT_ONLY", "")}'],
                   stdin=sp.DEVNULL, capture_output=True, timeout=600)
        text = r.stdout.decode(errors='replace').replace('\r', '')
        (CACHE/'last.log').write_text(text)
        print('\n'.join(l for l in text.splitlines() if re.search(r'\.\.\.|^OK|^Ran|^FAIL', l)))
        self.assertIn('VM_EXIT 0', text, text[-4000:])


if __name__ == '__main__':
    unittest.main()
