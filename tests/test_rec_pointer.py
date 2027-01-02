# SPDX-License-Identifier: MIT
"""The cover's touchpad from raw HID reports to macOS events, in a VM.

Real: the vendor driver's report descriptors, Linux HID, hid-multitouch and
evdev, the projected REC display with its main loop, the bridge's input switch
and XnuInput's event handling. Not real: the panel, IOKit, ARM64, and how the
gestures feel. The last two sources are cut out of their files, so a change
there is tested as well.

  apt install qemu-system-x86 busybox-static zstd gcc g++ libdrm-dev
  sudo python3 -IB tests/test_rec_pointer.py
"""
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import subprocess as sp
import unittest

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT/'tests/rec_pointer_vm'
BRIDGE = ROOT/'source/graphics/display-bridge'
CACHE = Path(os.environ.get('YUDI_POINTER_VM', ROOT/'out/rec-pointer-vm'))
NEED = ('qemu-system-x86_64', 'busybox', 'zstd', 'gcc', 'g++', 'cpio')
MODULES = 'netfs 9pnet 9pnet_virtio 9p overlay hid hid-generic hid-multitouch uhid'.split()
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


def between(text, start, end):
    if text.count(start) != 1:
        raise ValueError('source moved: '+start)
    i = text.index(start)
    return text[i:text.index(end, i)]


def cut(work):
    kext = (ROOT/'source/xnulinux/kexts/XnuInput/XnuInput.cpp').read_text()
    (work/'xnuinput-defs.inc').write_text(
        between(kext, 'enum : uint16_t { evSyn', '#if defined(YUDI_REC_PEN)')+between(kext, 'const uint8_t hidToLinux[256]', '\n// QEMU')+
        between(kext, 'struct Event {', '\n')+'\n'+between(kext, 'const uint16_t buttonKeys[6]', '\n')+'\n'+between(kext, 'int8_t clamp8', '\nIOFixed clampFixed'))
    (work/'xnuinput-body.inc').write_text(
        between(kext, 'void XnuInput::buttonsReport()', 'void XnuInput::event(')+
        # The battery and the power key are not a matter of pointing.
        re.sub(r'  if \(e\.type == YUDI_POWER_TYPE.*?\n  }\n', '', between(kext, 'void XnuInput::event(const Event &e)', 'void XnuInput::padEvent'), flags=re.S)+between(kext, 'void XnuInput::report()', 'void XnuInput::pollThread'))
    copy = work/'bridge'
    shutil.copytree(BRIDGE, copy)
    runpy.run_path(str(ROOT/'tools/boot-menu/trackpad/bridge.py'))['scroll'](copy)
    bridge = (copy/'mac-anland-fixed-shared.c').read_text()
    (work/'bridge-switch.inc').write_text(between(bridge, '            switch (ev.type) {', '        }\n\n        double now = now_ms();'))


def build():
    CACHE.mkdir(parents=True, exist_ok=True)
    root, version = kernel()
    work = CACHE/'build'
    shutil.rmtree(work, ignore_errors=True)
    tree = work/'tree'
    tree.mkdir(parents=True)
    stage = runpy.run_path(str(ROOT/'tools/boot-menu/trackpad/stage.py'))
    stage['stage'](tree)
    flags = ' '.join(f'-D{k}={v}' for k, v in stage['FLAGS'].items())
    common = tree/'vendor/anland/common'
    sh(f'gcc -std=gnu11 -O1 -g -Wall -Wextra -Werror -fsanitize=address,undefined {flags} -I{tree}/tools/boot-native -I{common} '
       f'-I/usr/include/libdrm {HERE}/display.c {common}/socket_utils.c -lm -lpthread -o {work}/display')
    cut(work)
    sh(f'gcc -O1 -c {common}/socket_utils.c -o {work}/socket.o; g++ -std=c++17 -O1 -g -Wall -Wno-missing-field-initializers '
       f'-I{work} -I{common} -I{work}/bridge {HERE}/guest.cpp {work}/socket.o -o {work}/guest')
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
class Pointing(unittest.TestCase):
    def test_vm(self):
        work, image = build()
        r = sp.run(['qemu-system-x86_64', '-M', 'q35', '-cpu', 'max', '-accel', 'tcg,thread=single', '-m', '1400', '-nographic',
                    '-no-reboot', '-net', 'none', '-kernel', image, '-initrd', work/'initrd.gz', '-device', 'virtio-rng-pci', '-virtfs',
                    'local,path=/,mount_tag=host,security_model=none,readonly=on,multidevs=remap', '-append',
                    f'console=ttyS0 quiet loglevel=3 panic=1 mitigations=off random.trust_cpu=on yudi.test={HERE}/inside.py '
                    f'yudi.build={work} yudi.only={os.environ.get("YUDI_POINTER_ONLY", "")}'],
                   stdin=sp.DEVNULL, capture_output=True, timeout=600)
        text = r.stdout.decode(errors='replace').replace('\r', '')
        (CACHE/'last.log').write_text(text)
        print('\n'.join(l for l in text.splitlines() if re.search(r'\.\.\.|^OK|^Ran|^FAIL', l)))
        self.assertIn('VM_EXIT 0', text, text[-6000:])


if __name__ == '__main__':
    unittest.main()
