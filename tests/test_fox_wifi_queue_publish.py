# SPDX-License-Identifier: MIT
"""Compare the same real station and WCL replay with one initial bind failure."""
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
WIFI=ROOT/'tools/boot-menu/wifi'
OUT=ROOT/'out/rec-wifi-next'


class InitialPublication(unittest.TestCase):
    def test_publication(self):
        OUT.mkdir(parents=True,exist_ok=True)
        runner=runpy.run_path(str(ROOT/'tests/test_fox_desktop_wifi.py'))['DesktopWireless']
        prior=os.environ.get('YUDI_PUBLISH_PRIOR')=='1'
        recipe=WIFI/'queue'/('reporter' if prior else 'publish')/'stage.py'
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            view=Path(tmp)
            tests=view/'tests'
            tests.mkdir()
            for src in (ROOT/'tests').glob('fox_wifi*'):
                if src.is_file(): (tests/src.name).symlink_to(src)
            inc=tests/'test_fox_desktop_wifi.inc'
            inc.write_text(('#define YW_PRIOR 1\n' if prior else '')+
                           (ROOT/'tests/test_fox_wifi_queue_publish.inc').read_text())
            desk=view/'tools/boot-menu/wifi/desktop'
            desk.mkdir(parents=True)
            (desk/'candidate.h').symlink_to(WIFI/'desktop/candidate.h')
            # The workstation mock supplies IOService, parent start and stop,
            # not the arm64e workloop/reporter classes. Use the pre-family
            # control fixture for that side only. Keep actual station sources.
            (desk/'stage.py').write_text(f'''from pathlib import Path
import runpy
def stage(root):
    w=runpy.run_path({str(recipe)!r})['stage'](root)
    stub=runpy.run_path({str(WIFI/'switch/guest/stage.py')!r})['stage'](root.parent/'fixture')
    control=w/'controller-probe.cpp'
    fixture=(stub/'controller-probe.cpp').read_text()
    begin='    // Both starts have succeeded.'
    end='void YudiWifiAbi::stop('
    def match(t): return t[t.index(begin):t.index(end)]
    if match(fixture)!=match(control.read_text()):
        raise ValueError('different match transaction')
    control.write_text(fixture)
    return w
''')
            runner.test_menu_choice.__globals__['ROOT']=view
            with patch.dict(os.environ,{'YUDI_DESKTOP_SANITIZE':'1'}):
                runner('test_menu_choice').test_menu_choice()


if __name__=='__main__':
    unittest.main()
