#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""A serial shell with a hard line cap and no here-document support."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from shlex import quote

DIAG = Path(__file__).resolve().parents[1]/'source/yudi-integration/diagnostics'


class Transfer(unittest.TestCase):
    def test_frames(self):
        for damage in (False,True):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as root:
                folder=Path(root)
                ack=folder/'messages'
                ack.touch()
                (folder/'dmesg').write_text('#!/bin/sh\nsed "s/^/fki: darwin console: /" messages\n')
                (folder/'dmesg').chmod(0o700)
                (folder/'sleep').write_text('#!/bin/sh\n/bin/sleep 0.01\n')
                (folder/'sleep').chmod(0o700)
                command=subprocess.check_output(['sh',DIAG/'forward-gpu-guest-log.sh','guest-command','S01','30'])
                # Use the real encoded length, and record the exact transferred program.
                script=(DIAG/'send-rec-console.sh').read_text().replace(
                    '/private/var/tmp/',root+'/').replace('>/dev/console','>>'+quote(str(ack))).replace(
                    '/usr/bin/base64 -D','/usr/bin/base64 -d').replace(
                    '/bin/sh "$yd/job" </dev/null','cp "$yd/job" delivered')
                serial=folder/'console'
                serial.touch()
                env={**os.environ,'PATH':root+':'+os.environ['PATH']}
                shell=subprocess.Popen(['sh'],cwd=root,stdin=subprocess.PIPE)
                tool=subprocess.Popen(['sh','-c',script,'host',str(serial),'S01'],env=env,cwd=root,
                                      stdin=subprocess.PIPE,stderr=subprocess.PIPE)
                try:
                    tool.stdin.write(command)
                    tool.stdin.close()
                    import time
                    stop=time.monotonic()+12
                    corrupt=damage
                    with serial.open() as lines:
                        while time.monotonic()<stop and tool.poll() is None:
                            line=lines.readline()
                            if not line:
                                time.sleep(.004)
                                continue
                            self.assertLessEqual(len(line),841)
                            self.assertNotIn('<<',line)
                            if corrupt and '"$yd/data"' in line and 'base64' not in line:
                                line=line.replace("printf '%s\\n' '","printf '%s\\n' 'AAAA",1)
                                corrupt=False
                            shell.stdin.write(line.encode())
                            shell.stdin.flush()
                    result=tool.wait(timeout=2)
                    if damage:
                        self.assertFalse(corrupt)
                        self.assertNotEqual(result,0)
                        self.assertFalse((folder/'delivered').exists())
                        self.assertIn(b'unconfirmed',tool.stderr.read())
                    else:
                        self.assertEqual(result,0,tool.stderr.read())
                        self.assertEqual(command,(folder/'delivered').read_bytes())
                finally:
                    if tool.poll() is None:
                        tool.kill()
                    tool.wait()
                    tool.stderr.close()
                    shell.stdin.close()
                    shell.wait(timeout=2)


if __name__=='__main__':
    unittest.main()
