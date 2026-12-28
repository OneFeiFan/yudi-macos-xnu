# SPDX-License-Identifier: MIT
"""Exercise real endpoint code and the private REC startup fragment without a device."""
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'tools/boot-menu/wifi/queue/address'


class Address(unittest.TestCase):
    def test_endpoint(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
            exe=Path(d)/'check'
            sp.run(['clang++','-std=c++17','-Werror','-Wall','-Wextra','-fsanitize=address,undefined','-fno-pie','-no-pie',
                    '-I',SRC,Path(__file__).with_suffix('.cpp'),'-o',exe],check=True)
            sp.run([exe],check=True)
            proj=runpy.run_path(str(SRC/'stage.py'))['stage'](Path(d)/'src')
            self.assertIn((SRC/'station.inc').read_text(),(proj/'station-probe.cpp').read_text())
            self.assertIn('session->identity.addr[0] & 2', (proj/'decision.inc').read_text())
            for file,sites in [('wifi-interface.inc',4),('attach-port.inc',1),('skywalk-port.inc',2)]:
                text=(proj/file).read_text()
                self.assertEqual(text.count('session->endpoint'),sites)
            self.assertIn('yw_same_station(&q->station, &session->identity)', (proj/'wifi-interface.inc').read_text())

    def test_privacy(self):
        fragment=(SRC/'privacy.sh').read_text()
        project=runpy.run_path(str(SRC/'package.py'))['project']
        script=project((SRC.parent.parent/'radio.sh').read_bytes())
        sp.run(['sh','-n'],input=script,check=True)
        self.assertLess(script.index(b'if yw_private_station'),script.index(b'YUDI_WIFI_RADIO_READY'))
        with tempfile.TemporaryDirectory() as d:
            t=Path(d)
            # Use only a test directory and a fake copy of the three applet calls.
            code=fragment.replace('/sys/class/net/wlan0','./dev').replace('/tmp/yudi-wifi','./state')
            (t/'dev').mkdir()
            (t/'state').mkdir()
            bb=t/'busybox'
            bb.write_text("""#!/bin/sh
set -eu
case "$1" in
 od) cat raw;;
 ip) test "$2 $3 $4 $5 $6" = 'link set dev wlan0 address'
     echo called >>calls
     case "$(cat action)" in fail) exit 1;; ok) echo "$7" >dev/address;; esac;;
 *) exit 1;;
esac
""")
            bb.chmod(0o700)
            def run(action='ok', up=0, raw='ff 23 45 67 8a ff', allowed=False):
                for name,value in [('raw',raw),('action',action),('dev/flags',str(up)),
                                   ('dev/address','00:10:20:30:40:50'),('calls','')]:
                    (t/name).write_text(value+'\n')
                r=sp.run(['sh','-eu'],input=code,text=True,cwd=t,capture_output=True,check=True)
                self.assertNotIn('23:45',r.stdout+r.stderr)
                self.assertEqual('YUDI_WIFI_REC_PRIVATE_READY' in r.stdout,allowed)
                if allowed:
                    self.assertEqual((t/'dev/address').read_text().strip(),'fe:23:45:67:8a:ff')
                return (t/'calls').read_text().count('called')
            self.assertEqual(run(allowed=True),1)
            self.assertEqual(run(action='fail'),1)
            self.assertEqual(run(action='stale'),1)
            self.assertEqual(run(up=1),0)
            self.assertEqual(run(raw='ab'),0)
            (t/'state/allow-once').touch()
            self.assertEqual(run(),0)


if __name__=='__main__':
    unittest.main()
