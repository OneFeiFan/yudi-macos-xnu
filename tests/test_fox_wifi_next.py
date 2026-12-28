# SPDX-License-Identifier: MIT
"""Replay a filtered native menu request and a stale request during first publication."""
import hashlib
import os
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
WIFI=ROOT/'tools/boot-menu/wifi'
OUT=ROOT/'out/rec-wifi-next-1228'


class Next(unittest.TestCase):
    def test_native(self):
        runner=runpy.run_path(str(ROOT/'tests/test_fox_wifi_queue_publish.py'))['InitialPublication']
        original=(ROOT/'tests/test_fox_wifi_switch_guest.inc').read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(),
                         '69b3a42398ed8cab6e01a1eba2062146188e875ea2f3cff0a7f3289f9b7f5fc5')
        old=original.decode()
        helpers=old[old.index('    auto answer='):old.index('    scan();\n')]
        test=Path(__file__).with_suffix('.inc').read_text().replace('    // NEXT_SWITCH_HELPERS',helpers)
        OUT.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            base=Path(tmp)
            tests=base/'tests'
            tests.mkdir()
            for x in (ROOT/'tests').iterdir():
                if x.is_file() and (x.name.startswith('fox_wifi') or x.name=='test_fox_desktop_wifi.py'):
                    (tests/x.name).symlink_to(x)
            (tests/'test_fox_wifi_queue_publish.inc').write_text(test)
            # Reuse the real station and previous IOKit fixture with the
            # two new projection choices. No original file is changed.
            view=base/'wifi'
            (view/'queue').mkdir(parents=True)
            (view/'queue/publish').symlink_to(WIFI/'queue/next')
            (view/'queue/reporter').symlink_to(WIFI/'queue/assoc')
            for name in ('switch','desktop'):
                (view/name).symlink_to(WIFI/name)
            runner.test_publication.__globals__.update(ROOT=base, WIFI=view, OUT=OUT)
            with patch.dict(os.environ,{'YUDI_PUBLISH_PRIOR':os.environ.get('YUDI_NEXT_BEFORE','0')}):
                runner('test_publication').test_publication()


if __name__=='__main__':
    unittest.main()
