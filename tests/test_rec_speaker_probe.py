# SPDX-License-Identifier: MIT
"""The speaker probe on a fake tablet. It reads, and changes nothing."""
from hashlib import sha256
from pathlib import Path
import os
import shutil
import subprocess as sp
import tempfile
import unittest

PROBE = Path(__file__).resolve().parents[1]/'tools/boot-menu/audio-work/speaker-probe.sh'
SHELLS = [s for s in (['dash'], ['mksh'], ['busybox', 'sh'], ['bash', '--posix']) if shutil.which(s[0])]


def put(root, **files):
    for name, text in files.items():
        p = root/name.replace('__', '/').replace('_dot_', '.')
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)


def snapshot(root):
    return {str(p.relative_to(root)): (p.is_symlink() and os.readlink(p)) or (p.is_file() and sha256(p.read_bytes()).hexdigest())
            for p in root.rglob('*')}


class Probe(unittest.TestCase):
    def run_probe(self, shell, root, mode, tools):
        bin_ = root.parent/'bin'
        shutil.rmtree(bin_, ignore_errors=True)
        bin_.mkdir()
        props = {'init.svc.recovery': 'running' if mode == 'recovery' else '', 'ro.boot.slot_suffix': '_a',
                 'ro.build.version.incremental': 'OS3.0.306.4'}
        cases = ''.join(f"{k}) echo '{v}' ;;\n" for k, v in props.items())
        scripts = dict({'getprop': f'case "$1" in\n{cases}esac\n'}, **tools)
        for name, body in scripts.items():
            (bin_/name).write_text('#!/bin/sh\n'+body)
            (bin_/name).chmod(0o755)
        out = root.parent/f'out-{mode}-{shell[0]}'
        r = sp.run([*shell, str(PROBE), str(out)], env={'PATH': f'{bin_}:/usr/bin:/bin', 'YUDI_PROBE_ROOT': str(root)},
                   stdout=sp.PIPE, stderr=sp.PIPE, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return out, r

    def tablet(self, d):
        root = Path(d)/'root'
        put(root, proc__asound__cards=' 0 [cape]: cape-snd-card\n', proc__modules='cs35l43_dlkm 1 0\nq6_dlkm 2 0\nqca6490 3 0\n',
            proc__asound__card0__pcm7p__sub0__status='state: RUNNING\n', proc__asound__card0__pcm7p__sub0__hw_params='rate: 48000\n',
            proc__asound__card0__pcm8p__sub0__status='closed\n')
        amp = root/'sys/bus/i2c/devices/0-0040'
        amp.mkdir(parents=True)
        (amp/'name').write_text('cs35l43\n')
        (root/'sys/bus/i2c/drivers/cs35l43').mkdir(parents=True)
        (amp/'driver').symlink_to('../../drivers/cs35l43')
        other = root/'sys/bus/i2c/devices/0-0062'
        other.mkdir()
        (other/'name').write_text('ktz8866\n')
        return root

    def vendor(self, at):
        for name, text in {'etc/audio/sku_cape/mixer_paths_cape.xml': '<mixer/>', 'etc/audio/sku_cape/resourcemanager.xml': '<rm/>',
                           'firmware/cs35l43-dsp1-spk-prot.wmfw': 'fw', 'etc/wifi.conf': 'private', 'etc/audio/other.txt': 'x'}.items():
            (at/name).parent.mkdir(parents=True, exist_ok=True)
            (at/name).write_text(text)

    def test_android_while_playing(self):
        for shell in SHELLS:
            with self.subTest(shell=shell), tempfile.TemporaryDirectory() as d:
                root = self.tablet(d)
                self.vendor(root/'vendor')
                mix = root/'vendor/bin/tinymix'
                mix.parent.mkdir(parents=True)
                mix.write_text('#!/bin/sh\n[ "$#" = 2 ] && [ "$1" = -D ] && echo "0 BOOL 1 AMP Enable On"\n')
                mix.chmod(0o755)
                before = snapshot(root)
                out, r = self.run_probe(shell, root, 'android', {'mount': 'exit 9\n', 'umount': 'exit 9\n'})
                self.assertEqual(before, snapshot(root), 'the probe changed something')
                self.assertIn('where=android playing=1 mixer=1', r.stdout)
                text = (out/'report.txt').read_text()
                for want in ('0-0040 name=cs35l43 driver=cs35l43', 'rate: 48000', 'cs35l43_dlkm', 'vendor/firmware/cs35l43-dsp1-spk-prot.wmfw bytes=2'):
                    self.assertIn(want, text)
                for never in ('ktz8866', 'qca6490', 'wifi.conf', 'other.txt'):
                    self.assertNotIn(never, text)
                self.assertEqual(sorted(p.name for p in (out/'files').iterdir()),
                                 ['vendor-etc-audio-sku_cape-mixer_paths_cape.xml', 'vendor-etc-audio-sku_cape-resourcemanager.xml'])
                self.assertIn('AMP Enable', (out/'mixer-0.txt').read_text())

    def test_recovery(self):
        for shell in SHELLS:
            if shell[0] == 'busybox':  # would run its own mount, not the mock
                continue
            with self.subTest(shell=shell), tempfile.TemporaryDirectory() as d:
                root = self.tablet(d)
                shutil.rmtree(root/'proc/asound')
                image, log = Path(d)/'image', Path(d)/'log'
                self.vendor(image)
                put(root, dev__block__mapper__vendor_a='')
                out, r = self.run_probe(shell, root, 'recovery', {
                    'mount': f'echo "mount $*" >> {log}\n[ "$1 $2 $3" = "-r -t ext4" ] && cp -R {image}/. "$5"\n',
                    'umount': f'echo "umount $1" >> {log}\nrm -rf "$1"/*\n'})
                self.assertIn('where=recovery playing=0 mixer=0', r.stdout)
                text = (out/'report.txt').read_text()
                self.assertIn('odm missing', text)
                self.assertIn('mixer_paths_cape.xml', text)
                self.assertFalse((out/'mnt').exists())
                calls = log.read_text().splitlines()
                self.assertTrue(all(c.startswith(('mount -r ', 'umount ')) for c in calls))
                self.assertEqual(sum(c.startswith('umount') for c in calls), 1)

    def test_refuses_existing_output(self):
        with tempfile.TemporaryDirectory() as d:
            r = sp.run(['sh', str(PROBE), d], stderr=sp.PIPE, env={'PATH': '/usr/bin:/bin', 'YUDI_PROBE_ROOT': d})
            self.assertEqual(r.returncode, 1)


if __name__ == '__main__':
    unittest.main()
