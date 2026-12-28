#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline rejection tests. No Apple files, sound input or network required."""
from pathlib import Path
import runpy
import struct
import subprocess as sp
import tarfile
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
VERIFY = runpy.run_path(str(ROOT/'tools/boot-native/audio-hal/verify.py'))
BUILD = VERIFY['BUILD']
FLOW = ROOT/'.github/workflows/audio-hal.yml'


class AudioPackage(unittest.TestCase):
    def test_manual_only(self):
        text = FLOW.read_text()
        self.assertIn('on:\n  workflow_dispatch:\n\npermissions:\n  contents: read\n',text)
        self.assertIn('runs-on: macos-26',text)
        self.assertIn('ref: '+BUILD['REV'],text)
        self.assertEqual(text.count('persist-credentials: false'),2)
        self.assertIn('build.py',text)
        self.assertIn('--xcode',text)
        self.assertLess(text.index('verify.py'),text.index('actions/upload-artifact'))
        self.assertIn('path: out/audio-inspect/',text)
        for denied in ('release.yml','workflow_call','install-kit.yml','codesign','contents: write'):
            self.assertNotIn(denied,text)

    def test_shell(self):
        # GitHub passes each run step to its own shell. Check without execution.
        body = FLOW.read_text().split('        run: |\n')[1:]
        self.assertEqual(len(body),3)
        for script in body:
            sp.run(['bash','-n'], input=script.split('\n      - ',1)[0], text=True, check=True)

    def test_wrong_macho(self):
        with TemporaryDirectory() as td:
            p = Path(td)/'header'
            for magic, cpu, sub, kind in ((0xfeedfacf,0x100000c,0,8),   # ordinary arm64
                                          (0xfeedfacf,0x100000c,2,1),   # arm64e object
                                          (0xfeedfacf,0x100000c,2,6),   # dylib
                                          (0xfeedfacf,0x1000007,2,8),   # x86
                                          (0xbebafeca,0x100000c,2,8)):  # universal
                p.write_bytes(struct.pack('<4I',magic,cpu,sub,kind))
                with self.assertRaisesRegex(ValueError,'thin arm64e'):
                    BUILD['check_arch'](p,8)

    def test_registration(self):
        info = dict(CFBundlePackageType='BNDL',CFBundleExecutable='XnuAudio',
                    CFBundleIdentifier='org.xnulinux.XnuAudio',CFBundleSupportedPlatforms=['MacOSX'],
                    CFPlugInTypes={BUILD['TYPE']:[VERIFY['FACTORY']]},
                    CFPlugInFactories={VERIFY['FACTORY']:'XnuAudio_Create'},
                    AudioServerPlugIn_LoadingConditions={'IOService Matching':[{'IOProviderClass':'XnuShm'}]},
                    AudioServerPlugIn_IOKitUserClients=['XnuShmUserClient'])
        service = dict(CFBundleIdentifier='org.xnulinux.driver.XnuShm',IOClass='XnuShm',
                       IOProviderClass='IOResources',IOResourceMatch='IOKit',IOMatchCategory='XnuShm')
        check = VERIFY['registration']
        check(info,service)
        for key,bad in (('CFBundleExecutable','XnuShm'),('CFPlugInTypes',{}),('CFPlugInFactories',{}),
                        ('AudioServerPlugIn_LoadingConditions',{}),('AudioServerPlugIn_Network',True),
                        ('AudioServerPlugIn_IOKitUserClients',['XnuShmUserClient','Extra'])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                check(dict(info,**{key:bad}),service)
        with self.assertRaisesRegex(ValueError,'personality'):
            check(info,dict(service,IOResourceMatch='XnuDisplay'))

    def test_bindings(self):
        check = VERIFY['inspect_bindings']
        deps, export, imports = list(VERIFY['DEPS']), ['_XnuAudio_Create'], VERIFY['REQUIRED']
        for d in [deps, deps+[VERIFY['CORE']]]:
            check(d,export,imports)
        for d,e,i in [(deps[:-1],export,imports), (deps+['@rpath/unknown.dylib'],export,imports),
                      (deps,[],imports), (deps,export+['_Other'],imports),
                      (deps,export,imports-{'_IOConnectUnmapMemory64'})]:
            with self.assertRaises(ValueError):
                check(d,e,i)

    def test_archive_allowlist(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            src = base/'source'
            src.write_bytes(b'example')
            src.chmod(0o755)
            (base/'other').write_bytes(b'unrelated')
            bundle = base/'ok.tar.gz'
            VERIFY['archive'](bundle,{'example':src})
            with tarfile.open(bundle) as archive:
                self.assertEqual(archive.getnames(),['example'])
                self.assertTrue(archive.getmember('example').mode & 0o111)
            link = base/'link'
            link.symlink_to(src)
            with self.assertRaisesRegex(ValueError,'invalid input'):
                VERIFY['archive'](base/'bad.tar.gz',{'example':link})


if __name__ == '__main__':
    unittest.main()
