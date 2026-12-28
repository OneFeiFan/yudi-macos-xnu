#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise the downloaded file pairing and the actual station launch arguments."""
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import tempfile
import unittest
import zipfile


@unittest.skipUnless(os.getenv('YUDI_INSTALLER_DIR'), 'requires the assembled installer')
class Bundle(unittest.TestCase):
    def test_match(self):
        kit = Path(os.environ['YUDI_INSTALLER_DIR']).resolve(strict=True)
        folder = kit/'rec-files'
        if json.loads((kit/'kernel/kernel.json').read_text()).get('memory_profile') != 'fki-loans-v1':
            self.assertFalse(folder.exists())
            return
        api = runpy.run_path(str(kit/'rec/tools/boot-menu/rec-files.py'))
        data = api['verify'](kit)
        desktop=api['has_client'](data['finder'])
        names=['Exchange.command','choose.pl','README.md','LICENSE']
        if desktop:
            names.extend(api['CLIENT']+n for n in ('Info.plist',api['EXEC']))
        with zipfile.ZipFile(folder/api['GUEST']) as z:
            self.assertIsNone(z.testzip())
            self.assertCountEqual(z.namelist(), ['Yudi-Exchange/'+n for n in names])
            self.assertEqual((z.getinfo('Yudi-Exchange/Exchange.command').external_attr >> 16) & 0o777, 0o755)

        hashes = {'rec-wifi/'+name:h for name,h in data['station'].items()}
        ram = dict(data['ram'])
        meta = dict(exchange={k:v for k,v in data.items() if k != 'host'}, wifi=dict(mode=api['WLAN']['MODE']))
        bind = api['binding']
        if desktop:
            menu=kit/'rec/tools/boot-menu'
            first=runpy.run_path(str(menu/'files/onboard/kit.py'))
            ram.update(first['verify'](kit)['ram'])
            with self.assertRaises(ValueError):
                bind(meta,hashes,ram)
            lock=runpy.run_path(str(api['POWER']))['desktop_lock']()
            meta.update(desktop=lock,kc_sha256=lock['kc_sha256'])
            hashes['firmware/kc.bin']=lock['kc_sha256']
            with self.assertRaises(ValueError):
                bind(dict(meta,desktop=dict(lock,executable='0'*64)),hashes,ram)
            with self.assertRaises(ValueError):
                bind(dict(meta,kc_sha256=lock['parent_kc']),hashes,ram)
        self.assertEqual(bind(meta,hashes,ram),api['FORMAT'])
        self.assertEqual(bind({},hashes,{}),'off')
        for group in (ram, hashes):
            for key in list(group):
                with self.subTest(member=key):
                    saved = group.pop(key)
                    with self.assertRaises(ValueError):
                        bind(meta,hashes,ram)
                    if desktop and key==first['RAM'][0]:
                        # The ELF itself is checked by check_image and verify.
                        group[key]=saved
                        continue
                    group[key] = '0'*64
                    with self.assertRaises(ValueError):
                        bind(meta,hashes,ram)
                    group[key] = saved
        for stale in ({},dict(meta,wifi={}),dict(meta,exchange=dict(meta['exchange'],finder='0'*64))):
            with self.assertRaises(ValueError):
                bind(stale,hashes,ram)
        with self.assertRaises(ValueError):
            bind(meta,hashes,{})

        # Only run the final argument selection. No networking, mounts or hardware.
        text = (folder/'guest.sh').read_text()
        suffix = text[text.rindex('\nset --\n'):].replace('/tmp/yudi-file-pick/owner','./owner')
        with tempfile.TemporaryDirectory() as d, socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as s:
            loader = Path(d)/'ld-linux-aarch64.so.1'
            loader.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            loader.chmod(0o700)
            owner = Path(d)/'owner'
            def launch(*options):
                p = subprocess.run(['sh','-ec','here=/example\n'+suffix,'test','ignored'],
                                   cwd=d,text=True,capture_output=True,check=True,timeout=4)
                self.assertEqual(p.stdout.splitlines(),['--library-path',os.path.realpath(d),
                                 '/example/xnu-net','192.168.77.3','--rec-dns',*options])
            launch()
            owner.touch()
            launch()
            owner.unlink()
            s.bind(str(owner))
            s.listen(1)
            launch('--file-flow')


if __name__=='__main__':
    unittest.main()
