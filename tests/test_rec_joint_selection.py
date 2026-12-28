# SPDX-License-Identifier: MIT
"""Small offline check for the joint-day REC control and its preceding profiles."""
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
SEL = runpy.run_path(str(ROOT/'tools/boot-menu/joint-day/selection.py'))
TARGET = ROOT/'out/rec-session-safe-1228/candidate'
NEW = ROOT/'out/rec-file-workday-1228/Yudi-Exchange-workday.zip'
MENU = Path('rec/tools/boot-menu')
CONTROL = Path('system/bin/yudi-select.sh')
OLD_PEN = 'cc13d63aa85e13ad43952a9bf8f7b5ca5c80135b4ec0e2dd8201171202de6d21'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Selection(unittest.TestCase):
    def test_reserved(self):
        # Even distinct full hashes cannot share a runtime directory.
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for prefix in ('b87b688de2e2685d', '1b570cd7e1852319',
                           '710b9aac16e6eaa8', 'b547db4849179a97'):
                (root/'candidate.conf').write_text(
                    f'revision=kit-{prefix}\nlauncher_sha256={prefix}{"0"*48}\n')
                with self.assertRaisesRegex(ValueError, 'reserved runtime'):
                    SEL['verify_launcher'](root)

    @unittest.skipUnless(TARGET.is_dir() and NEW.is_file(), 'needs local component set')
    def test_real_pair(self):
        with TemporaryDirectory(dir=ROOT/'out') as tmp:
            kit, proj = Path(tmp)/'installer', Path(tmp)/'projection'
            folder = kit/MENU/'wifi/switch/menu'
            archive = kit/'rec-files/Yudi-Exchange.zip'
            sha_lock = kit/MENU/'wifi/queue/init/menu.lock.json'
            files = [Path('select-kit.sh'), Path('rec/tools/installer/select-kit.sh'),
                     MENU/'yudi-recovery.sh', archive.relative_to(kit),
                     MENU/'wifi/queue/init/desktop.lock.json']
            files.extend(MENU/'wifi/queue'/q/'menu.lock.json' for q in ('init', 'assoc', 'next'))
            for name in files:
                (kit/name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(TARGET/'installer'/name, kit/name)
            shutil.copytree(TARGET/'installer'/folder.relative_to(kit), folder)
            shutil.copytree(TARGET/'projection', proj)
            api = folder/'release.py'
            before = runpy.run_path(str(api))['profiles']()
            old = before[-1]
            launch, bundle = SEL['LAUNCH'], SEL['ARCHIVE']
            shutil.copyfile(NEW, proj/bundle)
            with self.assertRaisesRegex(ValueError, 'Yudi-Exchange'):
                SEL['apply'](kit, proj)
            shutil.copyfile(NEW, archive)
            table = proj/'switch.json'
            self.assertEqual(sha(table), old['projection'])
            self.assertEqual(sha(proj/launch), old['launcher'])
            self.assertEqual(sha(api), SEL['OLD_API'])
            self.assertEqual(sha(sha_lock), SEL['OLD_MENU'])
            mapping = SEL['apply'](kit, proj)
            self.assertEqual(mapping, {launch: (proj/launch).read_bytes()})
            subprocess.run(['sh', '-n', str(proj/launch)], check=True)
            new = runpy.run_path(str(api))
            current = new['select']('projection', sha(table))
            self.assertEqual(new['profiles']()[:-1], before[:-1])
            self.assertEqual(current, new['select']('launcher', sha(proj/launch)))
            self.assertEqual(current['archive'], sha(NEW))
            self.assertEqual(current['input'], SEL['PEN'])
            self.assertEqual(current['selector'], sha(kit/'select-kit.sh'))
            self.assertEqual(current['recovery'], old['recovery'])
            for field in ('launcher', 'projection'):
                with self.assertRaisesRegex(ValueError, 'unknown'):
                    new['select'](field, old[field])
            controls = {str(CONTROL): current['selector'], 'system/bin/recovery': current['recovery'],
                        SEL['NATIVE']: SEL['PEN'], bundle: sha(NEW)}
            new['check_wake_input'](current, controls)
            for key in controls:
                bad = {bundle: old['archive'], SEL['NATIVE']: OLD_PEN}.get(key, '0'*64)
                with self.assertRaises(ValueError):
                    new['check_wake_input'](current, dict(controls, **{key: bad}))
            new['check_wake_input'](before[-2], {SEL['NATIVE']: OLD_PEN})
            with self.assertRaises(ValueError):
                new['check_wake_input'](before[-2], controls)
            print(json.dumps(dict(profiles=len(before), menu=sha(sha_lock), release=sha(api),
                                  projection=sha(table), launcher=sha(proj/launch)), sort_keys=True))


if __name__ == '__main__':
    unittest.main()
