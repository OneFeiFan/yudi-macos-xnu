# SPDX-License-Identifier: MIT
"""Exercise the actual recovery userspace on synthetic data, with no binfmt setup."""
import hashlib
import os
from pathlib import Path
import runpy
import shlex
import struct
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT / 'tools/boot-menu'
PAIR = runpy.run_path(str(MENU/'input-pair.py'))
PROGRAMS = ('sh', 'toybox', 'awk', 'linker64')
LIBRARIES = ('libc', 'libm', 'libdl', 'liblog', 'libcrypto', 'libselinux', 'libz',
             'ld-android', 'libc++', 'libpcre2', 'libpackagelistparser')


@unittest.skipUnless(os.getenv('YUDI_FOX_LOCAL_IMAGE') and os.getenv('QEMU_AARCH64'),
                     'requires trusted local Fox build and qemu-aarch64-static')
class RecoveryTools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bundle = Path(os.environ['YUDI_FOX_LOCAL_IMAGE']).resolve(strict=True)
        qemu = Path(os.environ['QEMU_AARCH64']).resolve(strict=True)
        expected, _ = PAIR['check_image'](bundle)
        # Extract an explicit set of regular files only. No archive path
        # becomes a filesystem destination and no system service is started.
        names = ['system/bin/'+p for p in PROGRAMS]
        names += ['system/lib64/'+p+'.so' for p in LIBRARIES]
        image = (bundle/'recovery.img').read_bytes()
        assert hashlib.sha256(image).hexdigest() == expected
        length = struct.unpack_from('<I', image, 12)[0]
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.work = root = Path(tmp.name).resolve()
        with tempfile.TemporaryFile() as data:
            sp.run(['lz4','-dc'],input=image[4096:4096+length], stdout=data,check=True)
            data.seek(0)
            files = PAIR['cpio_files'](data, names)
        for name in names:
            p = root/name
            p.parent.mkdir(exist_ok=True,parents=True)
            p.write_bytes(files[name])
            p.chmod(0o700)
        print('recovery',expected,'qemu',sp.check_output([qemu,'--version'],text=True).splitlines()[0])
        # Linux can dispatch these shims without registering a system-wide
        # interpreter. Each requested utility runs the original ARM64 ELF.
        tools = root/'path'
        tools.mkdir()
        cls.env = {'PATH': str(tools), 'HOME': str(root), 'TMPDIR': str(root), 'LC_ALL': 'C'}
        applets = ('cat chmod cmp cp cut dd dirname flock fsync grep id ln mkdir mktemp mv printf readlink '
                   'rm rmdir sed sha256sum stat touch').split()
        for tool in ['awk','sh',*applets]:
            # Invoke Bionic directly. QEMU -L also remaps "/" for Toybox
            # readlinkat(), but does not remap the rest of a fixture path.
            command = [str(qemu),'-E','LD_LIBRARY_PATH='+str(root/'system/lib64'),
                       str(root/'system/bin/linker64')]
            if tool in applets:
                command += [str(root/'system/bin/toybox'),tool]
            else:
                command.append(str(root/'system/bin'/tool))
            script = tools/tool
            script.write_text('#!/bin/sh\nexec '+shlex.join(command)+' "$@"\n')
            script.chmod(0o700)
        cls.sh = tools/'sh'

    def execute(self, script, *args, rc=0):
        p = sp.run([self.sh,'-c',script,'fixture',*args],cwd=self.work, env=self.env,
                   capture_output=True, text=True, timeout=45)
        self.assertEqual(p.returncode, rc, p.stdout+p.stderr)
        return p.stdout

    def test_storage(self):
        storage = runpy.run_path(str(ROOT/'tests/test_fox_storage.py'))
        pre = storage['PREFLIGHT'].replace('/sys/class/power_supply/battery','./power')
        self.assertNotIn('/sys/',pre)
        stage = storage['STAGE'].replace('0:0:700',f'{os.getuid()}:{os.getgid()}:700')
        lab = self.work
        power = lab/'power'
        power.mkdir()
        (power/'capacity').write_text('5\n')
        (power/'status').write_text('Discharging\n')
        disk = lab/'volume'
        disk.write_bytes(b'fixture')
        release = lab/'kit'
        payload = release/'guest/yudi-payload.img'
        payload.parent.mkdir(parents=True)
        payload.write_bytes(b'p'*1190)
        self.assertIn('reason=critical-battery',self.execute(pre, release, disk, rc=3))
        (power/'status').write_text('Charging\n')
        self.assertIn('required_kib=1026',self.execute(pre, release, disk))
        self.execute(stage,release,disk)
        state = lab/'volume.yudi'
        key = state/'keystore.bin'
        copy = state/payload.name
        self.assertEqual(key.stat().st_size,1048576)
        self.assertEqual(copy.read_bytes(), payload.read_bytes())
        original = [(f.stat().st_ino,f.stat().st_mtime_ns) for f in (key,copy)]
        self.assertIn('reuse=1',self.execute(pre,release,disk))
        self.execute(stage,release,disk)
        self.assertEqual(original,[(f.stat().st_ino,f.stat().st_mtime_ns) for f in (key,copy)])
        previous = state/('.payload-previous-'+PAIR['sha'](copy))
        payload.write_bytes(b'new')
        self.execute(stage,release,disk)
        self.assertEqual(copy.read_bytes(),b'new')
        self.assertEqual(previous.read_bytes(),b'p'*1190)
        self.assertEqual(key.stat().st_ino,original[0][0])

    def test_selection(self):
        # OS properties and ownership vary in a non-root Linux fixture.
        # All locking, mv/cmp, hashing, validation and shell code are real.
        root = self.work/'run'
        root.mkdir(mode=0o700)
        base = (ROOT/'tools/installer/select-kit.sh').read_text()
        script = '''getprop() {
    case "$1" in
        init.svc.recovery) echo running;;
        ro.product.device) echo yudi;;
        twrp.user.0.decrypt) echo 1;;
        *) exit 1;;
    esac
}
''' + base
        for key,value in (('/data/adb/yudi-macos',root),('/sys/module/',str(self.work)+'/sys/'),
                          ('/tmp/yudi-recovery-live',self.work/'live'),
                          ('/data/adb/modules/yudi.macos.launcher/launch.sh',self.work/'missing'),
                          ('/system/bin/yudi-launch.sh',ROOT/'magisk/launch.sh'),
                          ('"$(id -u)" = 0','1 = 1'),('0:0:700',f'{os.getuid()}:{os.getgid()}:700'),
                          ('0:0:600:1',f'{os.getuid()}:{os.getgid()}:600:1')):
            script=script.replace(key,str(value))
        self.assertNotIn('/data/adb/',script)
        def release(label):
            data=('test "$1" = --check || exit 22\necho YUDI_RELEASE_VERIFIED\n'
                  'echo YUDI_RECOVERY_READY=1\n# '+label+'\n').encode()
            digest = hashlib.sha256(data).hexdigest()
            folder = root/'releases'/('kit-'+digest[:16])
            folder.mkdir(mode=0o700,parents=True)
            (folder/'start.sh').write_bytes(data)
            (folder/'start.sh').chmod(0o700)
            for name in ('WORK-DISK','MACOS-BUILD','GRAPHICS','guest/yudi-payload.img','firmware/trustcache.bin'):
                path=folder/name
                path.parent.mkdir(exist_ok=True)
                path.write_text(name)
            return digest
        a,b = release('prior'), release('next')
        self.execute(script,'select',a)
        active=root/'active.conf'
        saved=active.read_bytes()
        self.execute(script,'select',b)
        self.assertIn(b,active.read_text())
        self.assertIn('YUDI_SELECTION_OK restore',self.execute(script,'restore-reviewed',b,a))
        self.assertEqual(active.read_bytes(),saved)


if __name__ == '__main__':
    unittest.main()
