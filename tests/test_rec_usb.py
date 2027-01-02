# SPDX-License-Identifier: MIT
"""yudi-usb.sh on a made-up tablet: what it hands over and when it lets go."""
import os
from pathlib import Path
import shutil
import signal
import subprocess as sp
import tempfile
import time
import unittest

TOOL = Path(__file__).resolve().parents[1]/'tools/boot-menu/usb/yudi-usb.sh'
SHELLS = [s for s in ('dash', 'mksh') if shutil.which(s)]


def until(check, what, seconds=12):
    end = time.time()+seconds
    while time.time() < end:
        if check():
            return
        time.sleep(.05)
    raise AssertionError(what)


class Usb(unittest.TestCase):
    def plug(self, name, speed='480', kind='00', number='2', product='Stick'):
        d = self.root/'sys/bus/usb/devices'/name
        d.mkdir(parents=True, exist_ok=True)
        for f, v in dict(bDeviceClass=kind, speed=speed, idVendor='1209', idProduct='5806', product=product, devnum=number).items():
            (d/f).write_text(v+'\n')
        (self.root/'sys/bus/usb/devices'/f'{name}:1.0').mkdir(exist_ok=True)

    def unplug(self, name):
        for d in (name, name+':1.0'):
            shutil.rmtree(self.root/'sys/bus/usb/devices'/d)

    def each(self, body):
        for shell in SHELLS:
            with self.subTest(shell=shell), tempfile.TemporaryDirectory() as t:
                self.root = Path(t)/'r'
                for d in ('sys/bus/usb/devices/usb1', 'sys/bus/platform/devices/a600000.ssusb', 'dev', 'tmp'):
                    (self.root/d).mkdir(parents=True)
                (self.root/'sys/bus/platform/devices/a600000.ssusb/speed').write_text('super\n')
                (self.root/'dev/xnu-usb').write_text('')
                program = Path(t)/'xnu-usb'
                program.write_text('#!/bin/sh\necho "$1 $2" >> "$YUDI_USB_ROOT/taken"\ntrap "echo left >> $YUDI_USB_ROOT/taken; exit" TERM\nwhile :; do sleep 0.1; done\n')
                env = dict(os.environ, YUDI_USB_ROOT=str(self.root), YUDI_USB_PROGRAM=str(program))
                self.status = lambda: sp.run([shell, TOOL, 'status'], env=env, capture_output=True, text=True).stdout
                log = open(Path(t)/'log', 'w+')
                p = sp.Popen([shell, TOOL, 'start'], env=env, stdout=log, stderr=sp.STDOUT, start_new_session=True)
                said = lambda: (Path(t)/'log').read_text()
                taken = lambda: (self.root/'taken').read_text().split('\n')[:-1] if (self.root/'taken').exists() else []
                try:
                    until(lambda: 'YUDI_USB_READY' in said(), 'not ready')
                    body(said, taken, p)
                finally:
                    if p.poll() is None:
                        os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
                    log.close()

    def test_takes_and_lets_go(self):
        def body(said, taken, p):
            wire = str(self.root/'dev/xnu-usb')
            self.assertIn('YUDI_USB_EMPTY', self.status())
            self.plug('1-1', kind='09')             # a hub, then what is behind it
            self.plug('1-1.2')
            until(lambda: taken() == ['1-1.2 '+wire], 'not taken')
            self.assertIn('YUDI_USB_TAKEN 1-1.2 1209:5806 speed=480 Stick', said())
            self.unplug('1-1.2')
            until(lambda: taken()[1:] == ['left'] and 'YUDI_USB_LEFT 1-1.2' in said(), 'kept')
            self.plug('1-1.2', number='7')
            until(lambda: len(taken()) == 3, 'not taken again')
            (self.root/'dev/xnu-usb').unlink()      # macOS has ended
            until(lambda: p.poll() == 0, 'goes on')
            self.assertEqual((taken()[-1], [x.name for x in (self.root/'tmp').iterdir()]), ('left', ['xnu-usb.log']))
        self.each(body)

    def test_too_fast(self):
        def body(said, taken, p):
            self.plug('2-1', speed='5000')
            until(lambda: 'YUDI_USB_REPLUG 2-1' in said(), 'says nothing')
            self.assertEqual((self.root/'sys/bus/platform/devices/a600000.ssusb/speed').read_text(), 'high\n')
            time.sleep(1.5)
            self.assertEqual((said().count('REPLUG'), taken()), (1, []))
            self.unplug('2-1')
            self.plug('1-1')
            until(lambda: len(taken()) == 1, 'not taken after it came back')
            os.kill(p.pid, signal.SIGTERM)
            until(lambda: p.poll() == 0 and taken()[-1] == 'left', 'does not stop')
        self.each(body)


if __name__ == '__main__':
    unittest.main()
