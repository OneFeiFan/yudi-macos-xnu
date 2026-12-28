#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Use the actual double-hotspot projection, private station and a single local ARM64 exchange.

YUDI_JOINT_FILES points to the new installer/ + projection/; YUDI_FILES_BASE to
the old b87 pair; YUDI_FETCH_CLIENT, YUDI_FIRST_FLOW, YUDI_PICK_BUILD (scratch)
and QEMU_AARCH64 are ordinary offline FILE-9 fixtures. No real network or disk.
With YUDI_FILES_CONTINUITY=1 the old pair must instead be the deployed 789ef796.
YUDI_FILES_PROJECTION can point to the separate double-hotspot source projection.
"""
import os
from pathlib import Path
import runpy
import shutil
import stat
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
JOINT = runpy.run_path(str(HERE.parent/'tools/boot-menu/joint-day/files.py'))
SAVE = runpy.run_path(str(HERE/'test_fox_first_save.py'))
SEND = runpy.run_path(str(HERE/'test_rec_file_workday_arm.py'))
digest = JOINT['digest']
ZIP = JOINT['ZIP']
FIRST = JOINT['FIRST']
READY = all(os.getenv(k) for k in ('YUDI_JOINT_FILES','YUDI_FILES_BASE','YUDI_FETCH_CLIENT',
                                    'YUDI_FIRST_FLOW','YUDI_PICK_BUILD','QEMU_AARCH64'))


@unittest.skipUnless(READY, 'needs joint-day pair, baseline, UI, QEMU and private flow fixture')
class JointFiles(unittest.TestCase):
    # Use the same libslirp Ethernet frames, TCP close, one-use ticket and GUI stand-ins
    # as the unmodified first-save test. Load the receipt readers from this actual pair.
    session = SAVE['FirstSave'].session
    fetch = SAVE['FirstSave'].fetch

    def test_download_and_send(self):
        self.assertTrue(__debug__ and os.geteuid()!=0)
        new = Path(os.environ['YUDI_JOINT_FILES']).resolve(strict=True)
        old = Path(os.environ['YUDI_FILES_BASE']).resolve(strict=True)/'installer'
        kit = new/'installer'
        mode = os.environ.get('YUDI_FILES_CONTINUITY','0')
        self.assertIn(mode, ('0','1'))
        continuity = mode=='1'
        target = 'CONTINUITY_' if continuity else ''
        projection = Path(os.environ.get('YUDI_FILES_PROJECTION',new/'projection')).resolve(strict=True)
        gui = projection/'gui'
        self.ui = Path(os.environ['YUDI_FETCH_CLIENT']).resolve(strict=True)
        self.expected = JOINT[target+'ARCHIVE']
        files, onboard = JOINT['read_pair'](kit)
        pair = files['verify'](kit)
        self.assertEqual(pair['finder'],self.expected)
        self.assertEqual(files['finder'](self.ui),(kit/'rec-files'/ZIP).read_bytes())
        self.assertEqual(digest(projection/JOINT['PREFIX']/ZIP),self.expected)
        self.assertEqual(digest(kit/'rec-onboard'/FIRST),JOINT[target+'CONTROLLER'])
        if continuity:
            self.assertEqual(digest(old/'rec-files'/ZIP),JOINT['ARCHIVE'])
            self.assertEqual(digest(old/'rec-onboard'/FIRST),JOINT['CONTROLLER'])
            self.assertEqual(digest(kit/'rec-files/files.json'),
                             '4de5a5299ac7ee800e08531ea61e77596d2cc07aed402b7a8da125a7203c04ce')
            self.assertEqual(digest(kit/'rec-onboard/onboard.json'),
                             'd5adb259985b9a62f197149f2d9082fbb3ae4e3adb09423591cda234feab4160')
        else:
            self.assertEqual(digest(old/'rec-files'/ZIP),JOINT['OLD'])
            self.assertEqual(digest(old/'rec-onboard'/FIRST),JOINT['INPUTS'][Path('rec-onboard')/FIRST])
        page = ET.parse(gui/'theme/portrait_hdpi/pages/reboot.xml')
        self.assertIsNotNone(page.find(".//page[@name='yudi_switch_review']"))
        self.assertEqual([n.text for n in page.findall(".//action[@function='yudiHost']")
                          if n.text and n.text.startswith('onboard')],['onboard','onboard_accept'])
        scratch = tempfile.TemporaryDirectory(dir=os.environ['YUDI_PICK_BUILD'])
        self.addCleanup(scratch.cleanup)
        self.work = work = Path(scratch.name).resolve()
        self.package = work/'received'
        self.package.mkdir(mode=0o700)
        SAVE['compile_picker'](work)
        self.assertEqual((gui/'pick.hpp').read_bytes(),(work/'pick.hpp').read_bytes())
        station = kit/'rec-radio/station'
        libs = work/'libs'
        libs.mkdir(mode=0o700)
        for row in (station/'RUN.sha256').read_text().splitlines():
            expected, name = row.split('  ',1)
            if '.so' in name:
                self.assertEqual(Path(name).name,name)
                src = station/'run'/name
                self.assertEqual(digest(src),expected)
                shutil.copyfile(src,libs/name)
        (libs/'ld-linux-aarch64.so.1').chmod(0o755)
        user = work/'runtime'/JOINT['PREFIX']
        user.mkdir(parents=True)
        for name, expected in SEND['EXPECTED'].items():
            src = kit/'rec-files'/name if name==onboard['BASE'] else libs/name
            self.assertEqual(digest(src),expected)
            shutil.copyfile(src,user/name)
            (user/name).chmod(0o755 if name in ('ld-linux-aarch64.so.1',onboard['BASE']) else 0o644)
        receipt = onboard['install'](kit,work/'runtime')
        for name, mode in ((FIRST,0o755),(ZIP,0o644)):
            self.assertEqual(digest(user/name),receipt['ram'][JOINT['PREFIX']+name])
            self.assertEqual(stat.S_IMODE((user/name).stat().st_mode),mode)
        (work/'user').symlink_to(user)
        flow = Path(os.environ['YUDI_FIRST_FLOW']).resolve(strict=True)
        self.assertEqual(digest(flow),'c230584bc2160b0cf277a0cf1f59067408ee7f343427add7d98afacc3069bdc0')
        (work/'flow').symlink_to(flow)
        print('paired picker',digest(gui/'pick.hpp'),'controller',digest(user/FIRST),
              'libslirp',digest(libs/'libslirp.so.0'),flush=True)
        with patch.dict(os.environ,{'YUDI_RADIO_LIBS':str(libs)}):
            delivered = self.fetch()
            self.assertEqual(digest(delivered),JOINT[target+'SENDER'])
            # Keep the actual curl-delivered file. The grant after receipt is independent.
            (work/'client').symlink_to(delivered)
            loader=[os.environ['QEMU_AARCH64'],user/'ld-linux-aarch64.so.1',
                    '--library-path',user,user/onboard['BASE']]
            for case,guest,host in [('stable',0,0), ('middle',7,1), ('ack',8,0)]:
                SEND['fixture'](work,loader,case,guest,host)
            if continuity:
                # Use bytes from the curl download, never a locally projected script.
                transfer=runpy.run_path(str(HERE/'test_rec_transfer_continuity.py'))
                for fault in ('lost','short-body'):
                    transfer['replay'](work,loader,delivered.read_bytes(),fault,9,SEND['T']['DATA'])
            # Force the two old/new mixes into the private simulated ramdisk:
            # even a valid ticket must not hand out an incompatible payload.
            stale = self.session()
            stale.source.write_bytes((old/'rec-files'/ZIP).read_bytes())
            stale.denied('stale-archive')
            self.assertTrue(stale.doCleanups())
            (user/FIRST).write_bytes((old/'rec-onboard'/FIRST).read_bytes())
            stale = self.session()
            stale.denied('stale-controller')
            self.assertTrue(stale.doCleanups())
            print('old ZIP/new controller and new ZIP/old controller both rejected',flush=True)


if __name__ == '__main__':
    if not READY:
        raise SystemExit('missing offline joint files inputs')
    unittest.main()
