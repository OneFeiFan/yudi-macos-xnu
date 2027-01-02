# SPDX-License-Identifier: MIT
"""The sound device's installer on a made-up macOS, and what its bundle asks for."""
from hashlib import sha256
from pathlib import Path
import plistlib
import re
import shutil
import subprocess as sp
import tempfile
import unittest

HAL = Path(__file__).resolve().parents[1]/'tools/boot-menu/sound/hal'


class Install(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.root, self.bin, self.kit = self.d/'root', self.d/'bin', self.d/'kit'
        for p in (self.root/'private/var/tmp', self.bin, self.kit, self.d/'src/XnuAudio.driver/Contents'):
            p.mkdir(parents=True)
        (self.d/'src/XnuAudio.driver/Contents/new').write_text('new')
        sp.run(['tar', '-czf', self.kit/'XnuAudio.tgz', '-C', self.d/'src', 'XnuAudio.driver'], check=True)
        digest = sha256((self.kit/'XnuAudio.tgz').read_bytes()).hexdigest()
        (self.kit/'install.sh').write_text((HAL/'install-sound.sh.in').read_text().replace('@SHA256@', digest))
        self.tool(id='echo 0', ioreg='echo "+-o XnuShm"', codesign='exit 0', chown='exit 0', sleep='exit 0', log='echo lines',
                  launchctl=f'echo "$*" >> {self.d}/calls', system_profiler='echo "Manufacturer: xnulinux"')
        self.driver = self.root/'Library/Audio/Plug-Ins/HAL/XnuAudio.driver'

    def tearDown(self):
        self.tmp.cleanup()

    def tool(self, **scripts):
        for name, body in scripts.items():
            (self.bin/name).write_text('#!/bin/sh\n'+body+'\n')
            (self.bin/name).chmod(0o755)

    def run_it(self, *args):
        # The script sets its own PATH, as sudo would not keep ours.
        text = re.sub(r'(?m)^PATH=.*$', f'PATH={self.bin}:/usr/bin:/bin', (self.kit/'install.sh').read_text())
        (self.kit/'run.sh').write_text(text)
        r = sp.run(['sh', self.kit/'run.sh', *args], env={'YUDI_SOUND_ROOT': str(self.root), 'PATH': '/usr/bin:/bin'}, capture_output=True, text=True)
        self.assertEqual(list((self.root/'private/var/tmp').iterdir()), [], 'left something behind')
        return r

    def test_install_update_remove(self):
        r = self.run_it()
        self.assertEqual((r.returncode, r.stdout.strip()), (0, 'YUDI_SOUND installed 平板扬声器'), r.stderr)
        self.assertEqual((self.driver/'Contents/new').read_text(), 'new')
        (self.driver/'Contents/old').write_text('x')
        self.assertEqual(self.run_it().returncode, 0)
        self.assertFalse((self.driver/'Contents/old').exists())
        self.assertEqual((self.d/'calls').read_text().split('\n')[0], 'kickstart -k system/com.apple.audio.coreaudiod')
        self.assertEqual(self.run_it('remove').returncode, 0)
        self.assertFalse(self.driver.exists())

    def test_refuses_and_keeps_the_old_one(self):
        self.driver.mkdir(parents=True)
        (self.driver/'mine').write_text('x')
        for why, change in (('signature', dict(codesign='exit 1')), ('no XnuShm', dict(codesign='exit 0', ioreg='exit 0')), ('用 sudo', dict(id='echo 501'))):
            self.tool(**change)
            r = self.run_it()
            self.assertEqual(r.returncode, 1)
            self.assertIn(why, r.stdout+r.stderr)
            self.assertTrue((self.driver/'mine').exists())
        self.tool(id='echo 0', ioreg='echo XnuShm')
        (self.kit/'XnuAudio.tgz').write_bytes(b'other')
        self.assertIn('FAIL archive', self.run_it().stdout)
        self.assertTrue((self.driver/'mine').exists())
        self.assertNotEqual(self.run_it('help').returncode, 0)

    def test_says_when_it_does_not_appear(self):
        self.tool(system_profiler='exit 0')
        r = self.run_it()
        self.assertEqual(r.returncode, 1)
        self.assertIn('FAIL coreaudiod does not show the device', r.stdout)

    def test_bundle(self):
        info = plistlib.loads((HAL/'Info.plist').read_bytes())
        # Only the sound memory, and nothing at all without it.
        self.assertEqual(info['AudioServerPlugIn_IOKitUserClients'], ['XnuShmUserClient'])
        self.assertEqual(info['AudioServerPlugIn_LoadingConditions'], {'IOService Matching': [{'IOProviderClass': 'XnuShm'}]})
        self.assertEqual(list(info['CFPlugInFactories'].values()), ['XnuAudio_Create'])
        self.assertFalse([k for k in info if 'Mach' in k or 'Network' in k])
        code = (HAL/'XnuAudio.c').read_text()
        self.assertIn('平板扬声器', code)
        self.assertIn('"xnulinux"', code)  # what the installer looks for


if __name__ == '__main__':
    unittest.main()
