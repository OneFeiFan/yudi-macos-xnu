# SPDX-License-Identifier: MIT
"""Native Wi-Fi join with real 802.11 handshakes, in a VM on virtual radios.

Real: hostapd, wpa_supplicant 2.10 with the projected REC module, the xnu-wifi
channel of xnu.ko as a kernel module, link.sh, lease.sh, guest.sh, xnu-net,
BusyBox DHCP, and the driver's WCL request parser. Not real: the QCA6490 and its
driver, macOS itself, ARM64. Needs root on x86-64 Ubuntu 24.04 and network
access for pinned sources. The build directory is reused between runs.

  apt install qemu-system-x86 hostapd iproute2 iw mksh busybox-static ethtool zstd dpkg-dev \\
      libnl-genl-3-dev libssl-dev libslirp-dev libglib2.0-dev pkg-config gcc make cpio
  sudo python3 -IB tests/test_rec_wifi_native.py
"""
import hashlib
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess as sp
import unittest

ROOT = Path(__file__).resolve().parents[1]
WIFI = ROOT/'tools/boot-menu/wifi'
HERE = ROOT/'tests/rec_wifi_vm'
CACHE = Path(os.environ.get('YUDI_WIFI_VM', ROOT/'out/rec-wifi-vm'))
NEED = ('qemu-system-x86_64', 'hostapd', 'ip', 'iw', 'mksh', 'busybox', 'ethtool', 'zstd', 'dpkg-source', 'pkg-config', 'gcc', 'make', 'cpio')
MODULES = ('fs/netfs/netfs', 'net/9p/9pnet', 'net/9p/9pnet_virtio', 'fs/9p/9p', 'fs/overlayfs/overlay', 'lib/crypto/libarc4',
           'net/wireless/cfg80211', 'net/mac80211/mac80211', 'drivers/net/wireless/virtual/mac80211_hwsim', 'drivers/net/veth',
           'crypto/ccm', 'crypto/cmac', 'net/llc/llc', 'net/802/stp', 'net/bridge/bridge')
WPA_FLAGS = '-O2 -g -D_FORTIFY_SOURCE=2 -I/usr/include/libnl3 -w'
READY = os.geteuid() == 0 and platform.machine() == 'x86_64' and all(map(shutil.which, NEED))


def sh(command, cwd=None, **env):
    r = sp.run(['sh', '-ec', command], cwd=cwd, env=dict(os.environ, **env), capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(command+'\n'+(r.stdout+r.stderr)[-3000:])
    return r.stdout


def kernel():
    """An unmodified Ubuntu kernel, its modules and headers."""
    root = CACHE/'kernel'
    if not root.exists():
        version = re.search(r'linux-image-(\S+-generic)', sh('apt-cache depends linux-image-generic'))[1]
        part = CACHE/'kernel.part'
        shutil.rmtree(part, ignore_errors=True)
        part.mkdir(parents=True)
        names = [f'linux-{p}-{version}' for p in ('image-unsigned', 'modules', 'modules-extra', 'headers')]
        sh('apt-get download '+' '.join([*names, 'linux-headers-'+version.removesuffix('-generic')]), part)
        sh('for f in *.deb; do dpkg-deb -x $f .; rm $f; done', part)
        part.rename(root)
    return root, next((root/'lib/modules').iterdir()).name


def supplicant(rec):
    """The same pinned Ubuntu source, configuration and patch as build.sh."""
    src = CACHE/'wpa'
    if not src.exists():
        deps = CACHE/'deps'
        deps.mkdir(exist_ok=True)
        for line in (WIFI/'ubuntu-arm64.sha256').read_text().splitlines():
            want, path = line.split()
            if '/wpa/' in path:
                f = deps/Path(path).name
                if not f.exists():
                    sh(f'curl -fsSL -m 200 -o {f} http://archive.ubuntu.com/ubuntu/{path}')
                if hashlib.sha256(f.read_bytes()).hexdigest() != want:
                    raise ValueError('wpa source digest')
        sh(f'dpkg-source --no-check -x {deps}/wpa_*.dsc {src}')
        sh(f'patch -s --batch --forward --fuzz=0 -p1 < {rec}/scan-station.patch', src/'wpa_supplicant')
    tree = src/'wpa_supplicant'
    shutil.copy(WIFI/'wpa.config', tree/'.config')
    shutil.rmtree(tree/'yudi', ignore_errors=True)
    (tree/'yudi').mkdir()
    for f in rec.iterdir():
        if f.suffix in ('.inc', '.h') or f.name == 'scan.c':
            shutil.copy(f, tree/'yudi')
    sh('touch main.c; make -j4 CC=gcc wpa_supplicant wpa_cli', tree, CFLAGS=WPA_FLAGS)
    return tree


def build():
    CACHE.mkdir(parents=True, exist_ok=True)
    work = CACHE/'build'
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    (ROOT/'out').mkdir(exist_ok=True)
    scratch = ROOT/'out/rec-wifi-native-src'
    shutil.rmtree(scratch, ignore_errors=True)
    rec = runpy.run_path(str(WIFI/'native/stage.py'))['rec'](scratch)
    root, version = kernel()
    tree = supplicant(rec)
    run = work/'run'
    run.mkdir()
    for f in ('link.sh', 'lease.sh'):
        shutil.copy(rec/f, run)
    shutil.copy(WIFI/'guest.sh', run)
    shutil.copy(tree/'wpa_supplicant', run/'real_wpa')
    shutil.copy(tree/'wpa_cli', run/'real_cli')
    sh(f'gcc -O1 -g -Wall -Werror -Wno-unused-function -I{rec} {HERE}/guestctl.c {rec}/scan-client.c -o {work}/guestctl')
    net = work/'net'
    net.mkdir()
    for f in (ROOT/'tools/installer/network').glob('xnu_net.c'):
        shutil.copy(f, net)
    for f in (ROOT/'tools/installer/network').glob('*.h'):
        shutil.copy(f, net)
    sh(f'patch -s --fuzz=0 -p1 -i {WIFI}/xnu-net-route.patch; cc -O2 -w -DYUDI_REC_RESOLVER -DYUDI_WIFI_ROUTE=1 '
       f'$(pkg-config --cflags slirp) xnu_net.c -o {work}/xnu-net $(pkg-config --libs slirp)', net)
    ko = work/'ko'
    ko.mkdir()
    for f in ('scan-host.h', 'scan-slot.h', 'scan-abi.h', 'leave-slot.h'):
        shutil.copy(rec/f, ko)
    shutil.copy(HERE/'xnu.c', ko)
    (ko/'Makefile').write_text('obj-m := xnu.o\n')
    sh(f'make -C {root}/usr/src/linux-headers-{version} M={ko} modules', ko)
    shutil.copy(ko/'xnu.ko', work)
    ird = work/'initrd'
    for d in ('bin', 'proc', 'dev', 'host', 'rw', 'new', 'mods'):
        (ird/d).mkdir(parents=True)
    shutil.copy(shutil.which('busybox'), ird/'bin/busybox')
    for m in MODULES:
        sh(f'zstd -dqf {root}/lib/modules/{version}/kernel/{m}.ko.zst -o {ird}/mods/{Path(m).name}.ko')
    shutil.copy(HERE/'init', ird)
    os.chmod(ird/'init', 0o755)
    sh(f'find . | cpio -o -H newc --quiet | gzip -1 > {work}/initrd.gz', ird)
    shutil.rmtree(scratch)
    return work, root/f'boot/vmlinuz-{version}'


@unittest.skipUnless(READY, 'needs root, x86-64 and '+', '.join(NEED))
class NativeJoin(unittest.TestCase):
    def test_real_handshakes(self):
        work, image = build()
        only = os.environ.get('YUDI_WIFI_ONLY', '')
        r = sp.run(['qemu-system-x86_64', '-M', 'q35', '-cpu', 'max', '-accel', 'tcg,thread=single', '-m', '1400', '-nographic',
                    '-no-reboot', '-net', 'none', '-kernel', image, '-initrd', work/'initrd.gz', '-device', 'virtio-rng-pci',
                    '-virtfs', 'local,path=/,mount_tag=host,security_model=none,readonly=on,multidevs=remap', '-append',
                    f'console=ttyS0 quiet loglevel=3 panic=1 mitigations=off random.trust_cpu=on '
                    f'yudi.test={HERE}/inside.py yudi.build={work} yudi.only={only}'],
                   stdin=sp.DEVNULL, capture_output=True, timeout=900)
        text = r.stdout.decode(errors='replace').replace('\r', '')
        (CACHE/'last.log').write_text(text)
        print('\n'.join(l for l in text.splitlines() if re.search(r'\.\.\.|^ok|^OK|^Ran|^FAIL|cipher=', l)))
        self.assertIn('VM_EXIT 0', text, text[-4000:])


if __name__ == '__main__':
    unittest.main()
