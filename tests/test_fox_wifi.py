"""Exercise the REC startup path without a radio, a real profile or a tablet."""
import hashlib
from pathlib import Path
import runpy
import socket
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
WIFI = ROOT / 'tools/boot-menu/wifi'
START = (ROOT / 'tools/device-launch/start.sh').read_text()


class RecoveryWifi(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.station = self.root / 'rec-wifi'
        self.station.mkdir()
        self.state = self.root / 'state'

    def invoke(self, text, *args):
        return subprocess.run(['sh', '-ec', text, 'test', *args], cwd=self.root, text=True,
                              capture_output=True, timeout=5)

    def test_radio(self):
        (self.root / 'linux64').symlink_to(ROOT / 'source/xnulinux/xnu-patches/include')
        for compiler, std, name in (('cc', 'c11', 'fox_wifi_radio.c'),
                                    ('c++', 'c++17', 'fox_wifi_guest.cpp')):
            with self.subTest(name=name):
                out = self.root / name.split('.')[0]
                subprocess.run([compiler, '-std='+std, '-Wall', '-Wextra', '-Werror',
                                '-I', self.root, Path(__file__).with_name(name), '-o', out],
                               check=True, timeout=30)
                subprocess.run([out], check=True, timeout=5)

    def test_station_lifecycle(self):
        self.station_replay([])

    def test_skywalk_interface(self):
        self.station_replay(['-DYUDI_WIFI_INTERFACE=1'])

    def test_xnu0_handoff(self):
        self.station_replay(['-DYUDI_WIFI_INTERFACE=1', '-DYUDI_WIFI_HANDOFF=1', '-pthread'])

    def test_skywalk_provider(self):
        self.station_replay(['-DYUDI_WIFI_INTERFACE=1', '-DYUDI_WIFI_HANDOFF=1',
                             '-DYUDI_WIFI_SKYWALK=1', '-pthread'])

    def station_replay(self, defines):
        client = self.root / 'client.o'
        test = self.root / 'lifecycle'
        flags = ['-Wall', '-Wextra', '-Werror', '-I', WIFI]
        subprocess.run(['cc', '-std=c11', *flags, '-c', WIFI / 'scan-client.c',
                        '-o', client], check=True, timeout=30)
        subprocess.run(['c++', '-std=c++17', *flags, *defines, Path(__file__).with_name('fox_wifi_lifecycle.cpp'),
                        client, '-o', test], check=True, timeout=30)
        subprocess.run([test], check=True, timeout=5)

    def test_stale_guest_headers_rejected_before_copy(self):
        import json
        handler = runpy.run_path(str(ROOT / 'tools/prepare-kit.py'))['stage_scan_probe']
        guest = self.root / 'guest'
        guest.mkdir()
        host = self.root / 'modules'
        header = host / 'build.x/xnulinux/xnu-ko/scan-abi.h'
        header.parent.mkdir(parents=True)
        header.write_bytes((WIFI / 'scan-abi.h').read_bytes())
        paths = [*(WIFI / name for name in ('scan-client.c', 'scan-guest.cpp', 'scan-once.cpp',
                                            'scan-abi.h', 'scan-client.h', 'wcl-scan.h')),
                 *(ROOT / 'source/xnulinux/kexts/XnuEthernet' / name
                   for name in ('XnuEthernet.cpp', 'XnuEthernet.json')),
                 *(ROOT / 'source/xnulinux/xnu-patches/include' / name
                   for name in ('linux64.h', 'linux64_abi.h'))]
        inputs = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
        meta = guest / 'probe.json'
        # A matching source set should reach the next (stage) guard.
        meta.write_text(json.dumps(dict(inputs=inputs)))
        with self.assertRaisesRegex(ValueError, 'Incompatible scan collection'):
            handler(ROOT / 'tools', self.root, (guest, host), self.station, 'baseline', {})
        for path in paths[-2:]:
            changed = dict(inputs, **{str(path.relative_to(ROOT)): '0'*64})
            meta.write_text(json.dumps(dict(inputs=changed)))
            with self.assertRaisesRegex(ValueError, 'different guest inputs'):
                handler(ROOT / 'tools', self.root, (guest, host), self.station, 'baseline', {})
        self.assertFalse((self.root / 'firmware').exists())

    def test_station_scan(self):
        tests = Path(__file__).parent
        cases = (("fox_wifi_scan.c", []),
                 ("fox_wifi_client.c", [WIFI / "scan.c", WIFI / "scan-client.c"]))
        for name, sources in cases:
            with self.subTest(name=name):
                binary = self.root / (name + ".test")
                subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                                tests / name, *sources, "-o", binary], check=True)
                subprocess.run([binary], check=True, timeout=10)

    def test_ordinary_launch_never_calls_radio_and_failed_radio_does_not_block_xnu(self):
        hook = START[START.index('# REC changes'):START.index('stage=trace')]
        self.assertLess(START.index(hook), START.index('launch insmod '))
        (self.station / 'auto.sh').write_text('echo CALLED; exit 7\n')
        probe = 'here=$PWD; base=$here/log; recovery=$1; record() { echo "$@"; }\n' + hook + 'echo CONTINUE'
        self.assertEqual(self.invoke(probe, '0').stdout, 'CONTINUE\n')
        self.assertFalse((self.root / 'log.wifi.log').exists())
        self.assertEqual(self.invoke(probe, '1').stdout, 'event=wifi_unavailable status=7\nCONTINUE\n')
        (self.station / 'auto.sh').unlink()
        self.assertEqual(self.invoke(probe, '1').stdout, 'CONTINUE\n')

    def test_cold_then_warm_without_reloading_or_joining(self):
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        sock.bind(str(self.root / 'display'))
        boot = (WIFI / 'auto.sh').read_text()
        for orig, dst in [('/tmp/yudi-recovery-live/display.sock', 'display'), ('/tmp/yudi-wifi', 'state'),
                          ('/sys/module/xnu', 'guest'), ('/sys/module/qca6490', 'qca'),
                          ('/sys/class/net/wlan0', 'wlan')]:
            boot = boot.replace(orig, str(self.root / dst))
        boot = boot.replace('$(id -u)', '0').replace('0:0:700', '$(id -u):$(id -g):700')
        boot = boot.replace('$(getprop ro.product.device)', 'yudi').replace(
            '$(getprop init.svc.recovery)', 'running').replace('$(getprop twrp.user.0.decrypt)', '1')
        (self.station / 'auto.sh').write_text(boot)
        (self.station / 'radio.sh').write_text('set -e; mkdir ../qca ../wlan; echo COLD\n')
        (self.station / 'link.sh').write_text('echo "$*"\n')
        (self.station / 'guest.sh').write_text('test "$1" = standby && echo YUDI_WIFI_ARMED\n')
        run = lambda: self.invoke('sh rec-wifi/auto.sh')
        self.assertEqual(run().stdout, 'COLD\nready\nYUDI_WIFI_DHCP_ARMED\n')
        self.assertEqual(run().stdout, 'ready\nYUDI_WIFI_DHCP_ARMED\n')
        (self.root / 'guest').mkdir()
        self.assertNotEqual(run().returncode, 0)
        (self.root / 'guest').rmdir()
        (self.state / 'run').unlink()
        (self.state / 'run').mkdir()
        self.assertNotEqual(run().returncode, 0)

    def test_control_can_be_ready_without_selecting_an_ssid(self):
        self.state.mkdir()
        (self.state / 'run').symlink_to(self.station)
        link = (WIFI / 'link.sh').read_text().replace('/tmp/yudi-wifi', str(self.state))
        link = link.replace('$(getprop ro.product.device)', 'yudi').replace(
            '$(getprop init.svc.recovery)', 'running').replace('/sys/class/net/wlan0', str(self.state))
        for file, script in [('busybox', 'exit 0'), ('ld-linux-aarch64.so.1',
                             'case "$*" in *wpa_supplicant*) exit 0;; *ping) echo PONG;; *) exit 99;; esac')]:
            p = self.station / file
            p.write_text('#!/bin/sh\n' + script + '\n')
            p.chmod(0o700)
        result = self.invoke(link, 'ready')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'YUDI_WIFI_CONTROL_READY\n')
        self.assertEqual((self.state / 'wpa.conf').read_text(), f'ctrl_interface={self.state}/ctrl\n')

    def test_no_profiles_or_changed_binaries_in_verified_release(self):
        stage = runpy.run_path(str(ROOT / 'tools/prepare-kit.py'))['stage_rec_wifi']
        stage(self.root, None)
        (self.root / 'GRAPHICS').write_text('b13\n')
        build = self.root / 'build'
        run = build / 'run'
        run.mkdir(parents=True)
        names = ['auto.sh', 'busybox', 'guest.sh', 'ld-linux-aarch64.so.1', 'lease.sh',
                 'libc.so.6', 'libcrypto.so.3', 'libglib-2.0.so.0', 'libm.so.6', 'libnl-3.so.200',
                 'libnl-genl-3.so.200', 'libpcre2-8.so.0', 'libslirp.so.0', 'link.sh', 'radio.sh',
                 'wpa_cli', 'wpa_supplicant', 'xnu-net']
        for name in names:
            (run / name).write_text(name)
        (build / 'RUN.sha256').write_text(''.join(f'{hashlib.sha256(n.encode()).hexdigest()}  {n}\n'
                                                 for n in sorted(names)))
        (run / 'wpa.conf').touch()
        with self.assertRaisesRegex(ValueError, 'file set'):
            stage(self.root, build)
        (run / 'wpa.conf').unlink()
        (run / 'radio.sh').write_text('changed')
        self.station.rmdir()
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            stage(self.root, build)


if __name__ == '__main__':
    unittest.main()
