#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compile the actual projected menu handlers with a private synthetic UI."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
MENU=os.environ.get('YUDI_AUDIO_MENU')
OUT=os.environ.get('YUDI_FLOW_OUT')
GEN=runpy.run_path(str(ROOT/'tools/boot-menu/audio-work/menu/stage.py'))
BASE=runpy.run_path(str(Path(__file__).with_name('fox_menu_fixture.py')))['PRE']


@unittest.skipUnless(MENU and OUT,'set YUDI_AUDIO_MENU and YUDI_FLOW_OUT to replay against a staged menu')
class AudioMenu(unittest.TestCase):
    def test_session(self):
        folder=Path(OUT).resolve()
        self.assertIn(ROOT/'out',folder.parents)
        folder.mkdir(mode=0o700,parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=folder) as td:
            tmp=Path(td)
            w=tmp/'candidate'
            meta=GEN['project'](Path(MENU),w)
            gui=w/'gui'
            for f in ('gui.cpp','action.cpp','pages.cpp','text.cpp','yudi-audio.hpp',GEN['XML']):
                print(f,meta['files']['gui/'+str(f)],flush=True)
            tree=ET.parse(gui/GEN['XML'])
            review=tree.find(".//page[@name='yudi_audio_review']")
            self.assertEqual([node.text for node in review.findall('button/action')],
                             ['audio_list','audio_previous','audio_next'])
            self.assertEqual(review.find('slider/action').text,'audio_accept')
            self.assertEqual({n.get('key') for n in review.findall('action/touch')},{'home','back'})
            items=[a.text for a in tree.findall(".//page[@name='reboot']//action[@function='yudiHost']")]
            self.assertNotIn('audio_list',items)
            entry=tree.find(".//page[@name='reboot']//listitem[@name='macOS · 选择本次 USB 音频输出']")
            self.assertEqual([(a.get('function'),a.text) for a in entry.findall('action')],
                             [('overlay',None),('page','yudi_audio_review')])
            for k in ('wifi_scan','onboard','select','inbox'):
                self.assertEqual(items.count(k),1)
            self.assertIn('yudi_audio_review',(gui/'action.cpp').read_text())
            self.assertEqual((gui/'pages.cpp').read_text().count('yudi_audio_cancel();'),4)
            self.assertIn('yudi_audio_text(mText==',(gui/'text.cpp').read_text())
            src=(gui/'gui.cpp').read_text()
            self.assertEqual(src.count('!yudi_audio_page() && !yudi_wifi_page()'),3)
            self.assertEqual(src.count('yudi_audio::finish();'),2)
            for key in ('ors_command_read();','Fox_Channel::HandleInput();'):
                self.assertIn('yudi_audio_cancel();\n\t\t\t\tyudi_wifi_cancel();\n\t\t\t\t'+key,src)
            pre=BASE.replace('void yudi_discard_pick();','void yudi_audio_cancel();\nvoid yudi_discard_pick();')
            pre=pre.replace('int gui_changePage(std::string page){',
                            'int gui_changePage(std::string page){\n    if(PageManager::page=="yudi_audio_review") yudi_audio_cancel();')
            core=src[src.index('namespace yudi_wifi_menu {'):src.index('struct YudiRecoveryHost {')]
            command=src[src.index('    bool command(bool check)'):src.index('    void release_input()')]
            handlers=src[src.index('void yudi_discard_pick() {'):src.index('int GUIAction::yudiStatus')]
            replay=(ROOT/'tests/test_fox_audio_menu.cpp').read_text()
            code=pre+core+command.replace('bool command','bool YudiRecoveryHost::command')+handlers+replay
            (w/'ui.cpp').write_text(code)
            (w/'owner.sh').write_text('set -eu\nexec ./exercise receiver\n')
            flags=['-O1','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all',
                   '-Igui','-Igui/yudi-usb','-Igui/yudi-usb/vendor/anland/common']
            env=dict(os.environ,TMPDIR=td,ASAN_OPTIONS='detect_leaks=1:halt_on_error=1')
            sp.run(['cc','-std=gnu11',*flags,'-c',ROOT/'tests/test_fox_audio_menu.c',
                    'gui/yudi-usb/vendor/anland/common/socket_utils.c'],cwd=w,env=env,check=True)
            sp.run(['c++','-std=c++17','-pthread','-no-pie',*flags,'ui.cpp','test_fox_audio_menu.o',
                    'socket_utils.o','-o','exercise'],cwd=w,env=env,check=True)
            sp.run([w/'exercise'],cwd=w,env=env,check=True,timeout=20)


if __name__=='__main__':
    unittest.main()
