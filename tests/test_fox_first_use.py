# SPDX-License-Identifier: GPL-3.0-or-later
"""First boot and Finder tasks without a tablet, desktop settings or real UI."""
import io
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess as sp
import tempfile
import unittest
import zipfile
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
MENU = ROOT/'tools/boot-menu'
PACK = runpy.run_path(str(MENU/'prepare.py'))
START = runpy.run_path(str(MENU/'locale/pack.py'))


class Guide(unittest.TestCase):
    def test_first_page(self):
        # Build the added page from the two shipped hunks, even on Linux CI
        # where no Android tree or OrangeFox private build is available.
        def additions(name):
            return '\n'.join(line[1:] for line in (MENU/name).read_text().splitlines()
                             if line.startswith('+') and not line.startswith('+++'))
        base, new = additions('orangefox.patch'), additions('first-use.patch')
        self.assertEqual(PACK['source_patch'](True),
                         PACK['source_patch']() + (MENU/'first-use.patch').read_bytes())
        first = '<page name="yudi_native">'
        page = first + base.split(first)[1].split('</page>')[0] + '</page>'
        tag = '<placement x="%center_x%" y="%slider_text_y%"'
        full = page.replace(tag, new.split('<string name=')[0] + tag)
        def check(text, guided):
            PACK['check_first_use'](ET.fromstring('<pages>'+text+'</pages>'), guided)
        check(page, False)
        check(full, True)
        for changed, guided in ((page, True), (full, False), (full+full, True),
                                (full.replace('row4_1_y', 'row3_1_y'), True),
                                (full.replace('yudi_first_press','yudi_first_lift'), True),
                                (full.replace('key="back"', 'key="power"'), True),
                                (full.replace('yudiHost','reboot'), True)):
            with self.assertRaises(ValueError):
                check(changed, guided)
        for index in (0,1):
            def keys(lines):
                rows = [x for x in lines.splitlines() if '<string name="yudi_' in x]
                half = len(rows)//2
                return '\n'.join(rows[index*half:index*half+half])
            translations = keys(base)+'\n'+keys(new)
            PACK['check_translations'](translations, True)
            self.assertIn('USB', translations)
            with self.assertRaises(ValueError):
                PACK['check_translations'](keys(base), True)
            with self.assertRaises(ValueError):
                PACK['check_translations'](translations, False)

    @unittest.skipUnless(os.getenv('YUDI_FOX_SOURCE'), 'needs pinned OrangeFox source')
    def test_replay_shortcut(self):
        with tempfile.TemporaryDirectory() as tmp:
            PACK['replay'](Path(os.environ['YUDI_FOX_SOURCE']), Path(tmp), PACK['source_patch'](True))

    @unittest.skipUnless(os.getenv('YUDI_FOX_THEME'), 'needs local recovery fonts')
    def test_default_theme(self):
        from PIL import ImageFont
        root = Path(os.environ['YUDI_FOX_THEME'])
        labels = [ET.fromstring(line[1:]).text for line in (MENU/'first-use.patch').read_text().splitlines()
                  if line.startswith('+') and '<string name=' in line]
        self.assertEqual(len(labels), 12)
        for name, rows in [('GoogleSans-Medium.ttf', labels[:6]), ('wqy-microhei.ttf', labels[6:])]:
            font = ImageFont.truetype(str(root/'fonts'/name), size=36)
            widths = [font.getbbox(label)[2] for label in rows]
            heights = [font.getbbox(label)[3]-font.getbbox(label)[1] for label in rows]
            print(name, 'widest', max(widths), 'height', max(heights))
            self.assertLess(max(widths), 1080-2*48)
            self.assertLess(max(heights), 60)


class Finder(unittest.TestCase):
    def setUp(self):
        # Reuse the real locale writer with the existing mock preference domain.
        case = runpy.run_path(str(ROOT/'tests/test_fox_locale.py'))['LocaleTest']()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.home = case.home
        self.base = self.home/'中文 有空格'
        self.base.mkdir()
        with zipfile.ZipFile(io.BytesIO(START['build']())) as z:
            self.assertEqual(z.testzip(), None)
            z.extractall(self.base)
        self.base /= 'Yudi-Start'
        self.backup, self.prefs = case.backup, case.prefs
        self.before = self.prefs.read_bytes()
        self.entry = self.base/'Start.command'
        (self.base/'user-language.sh').write_text(case.script)
        sh = self.entry.read_text().replace('/usr/bin/uname -s', 'printf Darwin')
        sh = sh.replace('/usr/bin/osascript', 'mock_dialog').replace('/usr/bin/open', './open')
        opener = self.base/'open'
        opener.write_text('#!/bin/sh\ntest "$*" = "-b com.apple.systempreferences" && echo open >>"$HOME/events"\n')
        opener.chmod(0o700)
        self.entry.write_text('''
mock_dialog() {
    test "$1" = ./FirstUse.applescript || exit 9
    echo "$2" >>"$HOME/events"
    case "$2" in
        start|backed)
            if [ "$answer" = error ]; then exit 9; fi
            if [ "$answer" = changed ]; then echo '["en","ja"]' >"$HOME/prefs"; echo prefer-hans
            else printf '%s\\n' "$answer"; fi ;;
    esac
}
''' + sh)

    def choose(self, answer, ok=True, **extra):
        trace = self.home/'events'
        trace.write_text('')
        env = dict(HOME=str(self.home), answer=answer, console='501', uid_test='501', finder='yes')
        r = sp.run(['/bin/sh', self.entry], cwd=self.home, env={**env, **extra},
                   capture_output=True, text=True, timeout=15)
        self.assertEqual(r.returncode == 0, ok, r.stderr)
        return trace.read_text().splitlines()

    def test_dialog_choices(self):
        self.assertEqual(self.choose('cancel'), ['start'])
        self.assertEqual(self.choose('settings'), ['start', 'open'])
        self.assertEqual(self.choose('error', False), ['start'])
        self.assertEqual(self.choose('restore', False), ['start'])
        self.assertEqual(self.choose('prefer-hans', False, console='503'), ['unavailable'])
        self.assertEqual(self.prefs.read_bytes(), self.before)
        self.assertFalse(self.backup.exists())

    def test_language_and_restore(self):
        self.assertEqual(self.choose('prefer-hans'), ['start', 'saved'])
        self.assertEqual(json.loads(self.prefs.read_text()), ['zh-Hans',*json.loads(self.before)])
        self.assertTrue(self.backup.is_file())
        self.assertEqual(self.choose('cancel'), ['backed'])
        self.assertEqual(self.choose('restore'), ['backed','saved'])
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.prefs.read_bytes(), self.before)

    def test_preference_change_while_open(self):
        self.assertEqual(self.choose('changed', False), ['start', 'changed'])
        self.assertEqual(json.loads(self.prefs.read_text()), ['en', 'ja'])
        self.assertFalse(self.backup.exists())

    def test_write_interrupted(self):
        self.assertEqual(self.choose('prefer-hans', False, FAIL_WRITE='1'), ['start','unavailable'])
        self.assertTrue(self.backup.exists())
        self.assertEqual(self.choose('restore'), ['backed','saved'])
        self.assertEqual(self.prefs.read_bytes(), self.before)
        self.assertFalse(self.backup.exists())

    def test_archive(self):
        data = START['build']()
        self.assertEqual(data, START['build']())
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(set(z.namelist()), {'Yudi-Start/'+name for name in
                ('Start.command','FirstUse.applescript','user-language.sh','README.md','GPL-3.0.txt')})
            for item in z.infolist():
                mode = item.external_attr >> 16
                self.assertTrue(stat.S_ISREG(mode))
                self.assertEqual(stat.S_IMODE(mode), 0o755 if item.filename.endswith('.command') else 0o644)
            self.assertEqual(z.read('Yudi-Start/user-language.sh'),(MENU/'locale/user-language.sh').read_bytes())


if __name__ == '__main__':
    unittest.main()
