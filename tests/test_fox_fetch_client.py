#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the offline optional Wi-Fi companion without a device, SDK or network."""
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import tempfile
import unittest

MENU = Path(__file__).resolve().parents[1]/'tools/boot-menu'
DELIVERY = runpy.run_path(str(MENU/'files/onboard/desktop.py'))
EX = DELIVERY['EXCHANGE']
CLIENT = os.getenv('YUDI_FETCH_CLIENT')


class Client(unittest.TestCase):
    def test_resealed_mixed_first_fetch_inputs(self):
        # A fresh outer table cannot bind an old first-fetch receipt to new tools.
        import json
        verify = DELIVERY['PREP']['verify']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            def put(name, raw):
                path = root/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(raw)
                return hashlib.sha256(raw).hexdigest()
            def seal():
                rows = (f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.relative_to(root)}'
                        for p in sorted(root.rglob('*')) if p.is_file() and p.name != 'SHA256SUMS')
                put('SHA256SUMS', ('\n'.join(rows)+'\n').encode())
            put('SOURCE-REVISION', b'7'*40)
            seal()
            self.assertEqual(verify(root), '7'*40)
            paths = {'LICENSE':'rec/LICENSE', 'RUN.sha256':'rec-radio/station/RUN.sha256',
                     'sources/Yudi-Exchange.zip':'rec-files/Yudi-Exchange.zip',
                     'rec-files.h':'rec/tools/installer/network/rec-files.h',
                     'rec-files.py':'rec/tools/boot-menu/rec-files.py'}
            for name in ('onboard/kit.py','flow.h','owner.h','Exchange.command','choose.pl','README.md'):
                paths[name] = 'rec/tools/boot-menu/files/'+name
            values = {k:put(v,k.encode()) for k,v in paths.items()}
            put('rec-onboard/onboard.json', json.dumps({'inputs':values}).encode())
            seal()
            self.assertEqual(verify(root), '7'*40)
            for key, path in paths.items():
                put(path, b'different')
                seal()
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, 'first-fetch input'):
                    verify(root)
                put(path, key.encode())

    def test_standard_kit_has_no_client(self):
        data = EX['finder']()
        self.assertFalse(EX['has_client'](hashlib.sha256(data).hexdigest()))
        self.assertNotIn(b'YudiWiFiConfirm.app/',data)
        with self.assertRaises(ValueError):
            EX['has_client'](hashlib.sha256(data+b'!').hexdigest())

    def test_cannot_mix_plain_and_bundled(self):
        import json
        pin = json.loads((MENU/'files/onboard/desktop.lock.json').read_bytes())
        self.assertTrue(EX['has_client'](pin['archive']))
        lock = runpy.run_path(str(EX['POWER']))['desktop_lock']()
        base = {n:'1'*64 for n in EX['RAM']}
        digest = lock['kc_sha256']
        hashes = {'firmware/kc.bin':digest, **{'rec-wifi/'+n:'2'*64 for n in EX['STATION']}}
        exchange = dict(schema=EX['FORMAT'],inputs=EX['sources'](),ram=base,
                        station={n:'2'*64 for n in EX['STATION']},finder=pin['archive'])
        meta = dict(exchange=exchange,wifi=dict(mode=EX['WLAN']['MODE']),desktop=lock,kc_sha256=digest)
        both = dict(base)
        both[EX['PREFIX']+EX['GUEST']]=pin['archive']
        controller = EX['PREFIX']+'yudi-file-first'
        with self.assertRaises(ValueError):
            EX['binding'](meta,hashes,both)
        both[controller]='3'*64
        self.assertEqual(EX['binding'](meta,hashes,both),EX['FORMAT'])
        with self.assertRaises(ValueError):
            EX['binding'](meta,hashes,dict(both,**{EX['PREFIX']+EX['GUEST']:pin['base']}))
        with self.assertRaises(ValueError):
            EX['binding'](dict(meta,desktop={}),hashes,both)
        with self.assertRaises(ValueError):
            EX['binding'](meta,dict(hashes,**{'firmware/kc.bin':lock['parent_kc']}),both)

    @unittest.skipUnless(CLIENT,'requires a locally built desktop client')
    def test_paired_files_only(self):
        with tempfile.TemporaryDirectory() as work:
            app=Path(work)/'ui'
            shutil.copytree(CLIENT,app)
            plain=EX['finder'](app)
            # A neighboring file must never be bundled accidentally.
            (app/EX['CLIENT']/'notes.txt').write_bytes(b'not part of delivery')
            self.assertEqual(plain,EX['finder'](app))
            for part in ('ui.json','build.json',EX['CLIENT']+'Info.plist',EX['CLIENT']+EX['EXEC']):
                path=app/part
                original=path.read_bytes()
                with self.subTest(part), self.assertRaises(ValueError):
                    path.write_bytes(original+b'!')
                    EX['finder'](app)
                path.write_bytes(original)
            target=app/EX['CLIENT']/EX['EXEC']
            target.unlink()
            target.symlink_to(Path(CLIENT).resolve()/EX['CLIENT']/EX['EXEC'])
            with self.assertRaises(ValueError):
                EX['finder'](app)


if __name__=='__main__':
    unittest.main()
