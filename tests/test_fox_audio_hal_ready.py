#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Cross-HAL negative checks. Only the explicit delivery test reads a real bundle."""
from io import BytesIO
import json
import os
from pathlib import Path
import runpy
import tarfile
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]
KIT=runpy.run_path(str(ROOT/'tools/boot-menu/audio-work/hal-ready/build.py'))
OUT=ROOT/'out/rec-audio-hal-ready'


class CrossAudio(unittest.TestCase):
    def setUp(self):
        OUT.mkdir(exist_ok=True,parents=True,mode=0o700)
        tmp=TemporaryDirectory(dir=OUT)
        self.addCleanup(tmp.cleanup)
        self.tmp=Path(tmp.name)

    def test_disallowed_members(self):
        for i,name in enumerate(('kc.bin','xnu.ko','../Info.plist','/x','hal.json',KIT['BINARY'])):
            with self.subTest(name=name):
                path=self.tmp/str(i)
                with tarfile.open(path,'w:gz') as arc:
                    item=tarfile.TarInfo(name)
                    item.size=1
                    if name=='hal.json':
                        arc.addfile(item,BytesIO(b'x'))
                    arc.addfile(item,BytesIO(b'x'))
                with self.assertRaisesRegex(ValueError,'unapproved'):
                    KIT['unpack'](path,{})

    def test_link_member(self):
        path=self.tmp/'link.tar.gz'
        with tarfile.open(path,'w:gz') as arc:
            item=tarfile.TarInfo('inspection.json')
            item.type=tarfile.SYMTYPE
            item.linkname='other'
            arc.addfile(item)
        with self.assertRaisesRegex(ValueError,'unapproved'):
            KIT['unpack'](path,{})

    def test_short_sources(self):
        path=self.tmp/'src.tar.gz'
        KIT['pack'](path,{'hal.json':b'{}'})
        with self.assertRaisesRegex(ValueError,'wrong source'):
            KIT['unpack'](path,{})

    @unittest.skipUnless(os.getenv('YUDI_AUDIO_HAL_DELIVERY'),'requires actual cross-linked delivery')
    def test_real_wrong_binding(self):
        folder=Path(os.environ['YUDI_AUDIO_HAL_DELIVERY']).resolve()
        self.assertTrue(folder.is_relative_to(ROOT/'out'))
        data=json.loads((folder/'inspection.json').read_bytes())
        with tarfile.open(folder/KIT['ARCHIVE'],'r:gz') as arc:
            binary=self.tmp/'bundle'
            binary.write_bytes(arc.extractfile(KIT['BINARY']).read())
            plist=self.tmp/'plist'
            plist.write_bytes(arc.extractfile(KIT['PLIST']).read())
        service=data['desktop']['service']
        expect=data['hal']['object_imports']
        wrong=dict(service,IOClass='wrong')
        with self.assertRaisesRegex(ValueError,'personality'):
            KIT['E']['verify'](binary,plist,wrong,expect)
        with self.assertRaisesRegex(ValueError,'imports differ'):
            KIT['E']['verify'](binary,plist,service,[x for x in expect if x!='_IOServiceOpen'])
        callbacks=KIT['E']['METHODS']
        with self.assertRaisesRegex(ValueError,'bad CoreAudio callback'):
            # Reject a changed ABI expectation without modifying the binary.
            before=callbacks[:]
            try:
                callbacks[0],callbacks[1]=callbacks[1],callbacks[0]
                KIT['E']['verify'](binary,plist,service,expect)
            finally:
                callbacks[:]=before


if __name__=='__main__':
    unittest.main()
