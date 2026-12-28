# SPDX-License-Identifier: MIT
"""Replay late InterfaceNamer registration with the real station and fake IOKit."""
from pathlib import Path
import os
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WIFI = ROOT / 'tools/boot-menu/wifi'
OUT = ROOT / 'out/rec-wifi-bsd-tests'


class BSDAttachment(unittest.TestCase):
    def replay(self, prior):
        runner = runpy.run_path(str(ROOT/'tests/test_fox_wifi_queue_publish.py'))['InitialPublication']
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as directory:
            work = Path(directory)
            tests = work/'tests'
            tests.mkdir()
            for src in (ROOT/'tests').iterdir():
                if src.is_file() and (src.name.startswith('fox_wifi') or src.name=='test_fox_desktop_wifi.py'):
                    (tests/src.name).symlink_to(src)
            (tests/'test_fox_wifi_queue_publish.inc').symlink_to(Path(__file__).resolve().with_suffix('.inc'))
            view = work/'wifi'
            (view/'queue').mkdir(parents=True)
            (view/'queue/publish').symlink_to(WIFI/'queue/bsd')
            (view/'queue/reporter').symlink_to(WIFI/'queue/init')
            for name in ('switch','desktop'):
                (view/name).symlink_to(WIFI/name)
            runner.test_publication.__globals__.update(ROOT=work, WIFI=view, OUT=OUT)
            with patch.dict(os.environ,{'YUDI_PUBLISH_PRIOR':str(int(prior))}):
                runner('test_publication').test_publication()

    def test_wireless_registration(self):
        import subprocess
        recipe = WIFI/'queue/media'
        OUT.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            projected = runpy.run_path(str(recipe/'stage.py'))['stage'](Path(tmp)/'projected')
            unit = (projected/'station-probe.cpp').read_text()
            port = (projected/'skywalk-port.inc').read_text()
            self.assertLess(unit.index('!ywPublishMedia(parent)'), unit.index('!IO80211InfraProtocol::initRadio'))
            self.assertLess(port.index('!ywStationMedia(q.registration)'), port.index('q.registration + YW_REG_MAC'))
            binary = Path(tmp)/'check'
            subprocess.run(['clang++','-std=c++17','-Wall','-Wextra','-Werror',
                            '-fsanitize=address,undefined','-I',recipe,
                            ROOT/'tests/test_rec_wifi_bsd_media.cpp','-o',binary],check=True)
            subprocess.run([binary],check=True)

    def test_active_image_timing(self):
        self.replay(True)

    def test_cold_attachment(self):
        self.replay(False)


if __name__ == '__main__':
    unittest.main()
