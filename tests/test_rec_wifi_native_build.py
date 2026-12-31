# SPDX-License-Identifier: MIT
"""The build entries of the native join.

xnu.ko: the real module sources and patches, with only the kernel's make
replaced. wpa_supplicant: a real ARM64 build when YUDI_STATION names an
unpacked result of tools/boot-menu/wifi/build.sh.
"""
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess as sp
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
WIFI = ROOT/'tools/boot-menu/wifi'
XNU = ROOT/'source/xnulinux'
BUILD = runpy.run_path(str(WIFI/'native/build.py'))
CHANNEL = ('scan-abi.h', 'scan-slot.h', 'scan-host.h')


class Build(unittest.TestCase):
    def test_solo_connect_guard(self):
        # Exercise the generated entry up to the wlan0 check, with no live radio.
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as tmp, socket.socket(socket.AF_UNIX) as sock:
            d = Path(tmp)
            script = (BUILD['STAGE']['rec'](d/'native')/'link.sh').read_text()
            guard, marker, _ = script.partition('test -d /sys/class/net/wlan0')
            self.assertTrue(marker)
            guard = (guard.replace('/tmp/yudi-wifi/run', '"$DIR"')
                     .replace('/tmp/yudi-recovery-live/display.sock', '"$DIR/display.sock"')
                     .replace('/sys/module/xnu/parameters/rec_wifi_native', '"$DIR/native-flag"'))
            getprop = """getprop() {
                case "$1" in
                    ro.product.device) echo "$MODEL";;
                    init.svc.recovery) echo "$SERVICE";;
                    twrp.user.0.decrypt) echo "$UNLOCKED";;
                    *) return 1;;
                esac
            }
            """

            def allowed(action='connect', service='stopped', unlocked='1', flag='Y', model='yudi'):
                (d/'native-flag').write_text(flag)
                env = dict(os.environ, DIR=str(d), MODEL=model, SERVICE=service, UNLOCKED=unlocked)
                result = sp.run(['sh', '-c', getprop + guard, 'link.sh', action], env=env, capture_output=True)
                self.assertIn(result.returncode, (0, 1), result.stderr)
                return result.returncode == 0

            self.assertTrue(allowed('ready', 'running'))
            self.assertFalse(allowed())
            sock.bind(str(d/'display.sock'))
            self.assertTrue(allowed())
            self.assertFalse(allowed('ready'))
            self.assertFalse(allowed(service=''))
            self.assertFalse(allowed(unlocked='0'))
            self.assertFalse(allowed(flag='N'))
            self.assertFalse(allowed(model='other'))

    def test_module_gets_the_whole_channel(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
            d = Path(d)
            # As tools/build-kmods.sh leaves it for the later recipes.
            tree = d/'modules/build.1'
            shutil.copytree(XNU/'xnu-ko', tree/'xnulinux/xnu-ko')
            ko = tree/'xnulinux/xnu-ko'
            for patch in (XNU/'fki-memory/xnu-ko.patch', XNU/'fki-memory/host-service.patch', WIFI/'scan-host.patch'):
                sp.run(['patch', '-s', '--batch', '--fuzz=0', '--no-backup-if-mismatch', '-p1', '-i', patch], cwd=ko, check=True)
            for name in CHANNEL:
                shutil.copy(WIFI/name, ko)
            native = BUILD['STAGE']['rec'](d/'native')
            deployed = runpy.run_path(str(WIFI/'workday/stage.py'))['stage'](d/'deployed')
            real, seen = sp.run, {}

            def run(command, **options):
                if command[0] != 'make':
                    return real(command, **options)
                folder = Path(next(a for a in command if str(a).startswith('M='))[2:])
                seen.update({n: (folder/n).read_text() for n in CHANNEL})
            with mock.patch('subprocess.run', run):
                (d/'base').mkdir()
                BUILD['module_build'](native)(d/'base', deployed, d/'modules', d/'kernel')
            # The recipe adds its disk ordering after the headers.
            expected = d/'expected'
            expected.mkdir()
            for name in CHANNEL:
                shutil.copy(native/name, expected)
            shutil.copy(ko/'xnu_main.c', expected)
            real(['patch', '-s', '-p1', '--batch', '--forward', '--fuzz=0', '-i', WIFI/'after-disk.patch'], cwd=expected, check=True)
            for name in CHANNEL:
                self.assertEqual(seen[name], (expected/name).read_text(), name)
                self.assertNotEqual(seen[name], (WIFI/name).read_text(), name)
            self.assertIn('yw_take_secret', seen['scan-host.h']+seen['scan-slot.h'])
            # The recipe still refuses a tree that is not the reviewed one.
            (ko/'scan-slot.h').write_text('changed')
            shutil.rmtree(d/'base')
            (d/'base').mkdir()
            with self.assertRaises(ValueError):
                BUILD['module_build'](native)(d/'base', deployed, d/'modules', d/'kernel')

    def test_gpu_module_goes_first(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
            d = Path(d)
            ko = d/'modules/build.1/xnulinux/xnu-ko'
            shutil.copytree(XNU/'xnu-ko', ko)
            for patch in (XNU/'fki-memory/xnu-ko.patch', XNU/'fki-memory/host-service.patch', WIFI/'scan-host.patch'):
                sp.run(['patch', '-s', '--batch', '--fuzz=0', '--no-backup-if-mismatch', '-p1', '-i', patch], cwd=ko, check=True)
            for name in CHANNEL:
                shutil.copy(WIFI/name, ko)
            native = BUILD['STAGE']['rec'](d/'native')
            deployed = runpy.run_path(str(WIFI/'workday/stage.py'))['stage'](d/'deployed')
            real, made = sp.run, []

            def run(command, **options):
                if command[0] != 'make':
                    return real(command, **options)
                folder = Path(next(a for a in command if str(a).startswith('M='))[2:])
                made.append((list(map(str, command)), {p.name for p in folder.iterdir()}, options['env']['PATH']))
                if folder.name == 'xnu-ko':
                    self.assertIn('yudi_gpu_start(&gpu_guest', (folder/'xnu_main.c').read_text())
            with mock.patch('subprocess.run', run):
                (d/'base').mkdir()
                BUILD['module_build'](native, True)(d/'base', deployed, d/'modules', d/'kernel')
            (gpu, files, path), (xnu, _, other) = made
            self.assertLessEqual({'yudi_gpu.c', 'gpu-link.h', 'gpu-ioctl.h', 'wire.h', 'Makefile'}, files)
            self.assertEqual(path, other)              # the same compiler
            self.assertEqual([a for a in gpu if a.startswith(('LLVM', 'CC=', 'ARCH', 'CLANG'))], [a for a in xnu if a.startswith(('LLVM', 'CC=', 'ARCH', 'CLANG'))])
            symbols, = (a for a in xnu if a.startswith('KBUILD_EXTRA_SYMBOLS='))
            self.assertTrue(symbols.endswith('yudi-gpu/Module.symvers'))
            self.assertFalse(any(a.startswith(('KBUILD_EXTRA', 'AFLAGS_world')) for a in gpu))

    def test_gpu_module_changes_nothing_else(self):
        names = BUILD['ENTRIES']
        old = ({'a': 1}, {'                 U a'}, [b'depends=yudi-scanout', b'name=xnu'])
        new = ({'a': 1, **{n: 2 for n in names}}, {'                 U a', *(f'                 U {n}' for n in names)},
               [b'depends=yudi_gpu,yudi-scanout', b'name=xnu'])
        self.assertEqual(BUILD['without_gpu'](new), old)
        with self.assertRaises(ValueError):
            BUILD['without_gpu'](old)

    def test_changed_recipe_is_refused(self):
        with self.assertRaisesRegex(ValueError, 'review leave-pair.py'):
            BUILD['recipe'](WIFI/'leave-pair.py', [('no such line', '')])

    @unittest.skipUnless('YUDI_STATION' in os.environ and shutil.which('aarch64-linux-gnu-gcc'), 'set YUDI_STATION')
    def test_wpa_for_the_tablet(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
            out = Path(d)/'wpa'
            BUILD['wpa'](Path(os.environ['YUDI_STATION']), out)
            info = sp.check_output(['aarch64-linux-gnu-readelf', '-hsW', out/'wpa_supplicant'], text=True)
            for word in ('AArch64', 'yw_dedicated', 'yw_lease_release'):
                self.assertIn(word, info)
            self.assertIn('yudi-native', (out/'link.sh').read_text())
            self.assertIn(
                'key_mgmt=NONE|key_mgmt=WPA2-PSK|key_mgmt=WPA2-PSK-SHA256|key_mgmt=SAE)',
                (out/'lease.sh').read_text())


if __name__ == '__main__':
    unittest.main()
