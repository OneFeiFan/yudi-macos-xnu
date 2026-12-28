#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run the actual paired station's launch logic against private, fake REC paths."""
from pathlib import Path
import os
import socket
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.getenv('YUDI_INSTALLER_DIR'), 'needs the assembled kit')
class Preboot(unittest.TestCase):
    def test_ready(self):
        kit=Path(os.environ['YUDI_INSTALLER_DIR']).resolve(strict=True)
        if not (kit/'rec-wlan').exists():
            self.skipTest('not a WLAN package')
        with tempfile.TemporaryDirectory() as d,socket.socket(socket.AF_UNIX,socket.SOCK_DGRAM) as ctrl, \
                socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as display:
            root=Path(d)
            src=root/'rec-wifi'
            src.mkdir()
            state=root/'wifi'
            state.mkdir(mode=0o700)
            (state/'ctrl').mkdir()
            (state/'run').symlink_to(src)
            ctrl.bind(str(state/'ctrl/wlan0'))
            (root/'sys/class/net/wlan0').mkdir(parents=True)
            (root/'sys/module/qca6490').mkdir(parents=True)
            script=(kit/'rec-wlan/auto.sh').read_text()
            for old,new in [('/sys/',str(root/'sys')+'/'),('/tmp/yudi-recovery-live',str(root/'session')),
                            ('/tmp/yudi-wifi',str(state)),('/system/bin/yudi-wifi-offers',str(root/'scan')),
                            (' = 0:0:700',' = %s:%s:700'%(os.getuid(),os.getgid())),
                            ('$(id -u)','0')]:
                self.assertIn(old,script)
                script=script.replace(old,new)
            def write(path,text):
                path.write_text('#!/bin/sh\nset -eu\n'+text+'\n')
                path.chmod(0o700)
            write(src/'auto.sh',script)
            write(root/'getprop','''case "$1" in
              init.svc.recovery) echo running;;
              ro.product.device) echo yudi;;
              twrp.user.0.decrypt) echo 1;;
              *) exit 91;;
            esac''')
            write(src/'lease.sh','test "$1" = recover\necho recover >> "$CASE/trace"')
            write(src/'link.sh','''test "$1" = ready
test "$YUDI_REC_SCAN" = 1
test ! -e /proc/$$/fd/5
echo ready >> "$CASE/trace"
echo 19 > "$CASE/wifi/wpa.pid"
echo NOT_A_SCANNER_ROW''')
            write(root/'scan','''test "$#" = 0 && test "$YUDI_REC_SCAN" = 1 && test -p /proc/$$/fd/1 || exit 42
echo scan >> "$CASE/trace"
echo "020102030405 74657374"''')
            write(src/'guest.sh','test "$1" = standby\necho armed >> "$CASE/trace"\necho YUDI_WIFI_ARMED')
            env=dict(PATH=str(root)+':/usr/bin:/bin',CASE=str(root))
            def launch(*args,ok=False):
                p=subprocess.run(['sh',src/'auto.sh',*args],cwd=root,capture_output=True,
                                 env=env,text=True,timeout=7)
                self.assertEqual(p.returncode==0,ok,p.stderr)
                return p.stdout
            self.assertEqual(launch('offers'),'')
            self.assertFalse((root/'trace').exists())
            (root/'WIFI-ONCE').write_text('paired\n')
            self.assertEqual(launch('offers',ok=True),'020102030405 74657374\n')
            self.assertEqual((root/'trace').read_text(),'recover\nready\nscan\n')
            self.assertFalse((state/'allow-once').exists())
            (root/'session').mkdir()
            display.bind(str(root/'session/display.sock'))
            self.assertEqual(launch('offers'),'')
            self.assertEqual(launch('bad'),'')
            env['YUDI_REC_SCAN']='1'
            self.assertIn('YUDI_WIFI_DHCP_ARMED',launch(ok=True))
            self.assertEqual((root/'trace').read_text(),'recover\nready\nscan\nrecover\nready\narmed\n')
            self.assertFalse((state/'allow-once').exists())

if __name__=='__main__':
    unittest.main()
