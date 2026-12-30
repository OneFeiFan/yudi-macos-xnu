# SPDX-License-Identifier: MIT
"""Runs inside the VM: raw HID reports of the keyboard cover in, macOS events out.

inside.py BUILD [test names]
"""
import fcntl
import os
from pathlib import Path
import queue
import re
import struct
import subprocess as sp
import sys
import threading
import time
import unittest

BUILD = Path(sys.argv[1])
# Report descriptors and ids from nanosic_driver.ko of OS3.0.6.0 (d87f6340).
FINGER = ('a102050d094215002501750195018102093281020947810295058103750809519501810205011500263f0b7510550f6511'
          '09303500467c00810209312607074644008102c0')
COVER = {
    'Keyboard': (0xa3, '05010906a1018505050719e029e71500250175019508810281039505050819012905910295017503910195067508150026a4000507'
                 '19002aa4008100c0'),
    'Mouse': (0xa2, '05010902a10185020901a10005091901290515002501950575018102950175038101050109300931093816008026ff7f75109503'
              '8106c0c0'),
    'Touch': (0xa1, '050d0905a1018519150025013500450175019502050909010902810295068101050d0922'+FINGER*3+
              '050d0954950175081500250881020955b102c0'),
    'Consumer': (0xa4, '050c0901a1018506150026800319002a8003751095018100c0'),
}


class Hid:
    """What the vendor driver does with hid_allocate_device(), through uhid."""
    def __init__(self, name):
        product, rd = COVER[name]
        rd = bytes.fromhex(rd)
        self.fd = os.open('/dev/uhid', os.O_RDWR)
        os.write(self.fd, struct.pack('<I128s64s64sHHIIII', 11, b'Xiaomi '+name.encode(), b'', b'', len(rd), 6, 0x15d9, product, 0, 0)+rd.ljust(4096, b'\0'))
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                e = os.read(self.fd, 4380)
            except OSError:
                return
            kind, = struct.unpack_from('<I', e)
            if kind == 9:  # GET_REPORT: the vendor driver has no answer either
                os.write(self.fd, struct.pack('<IIHH', 10, struct.unpack_from('<I', e, 4)[0], 5, 0))
            elif kind == 13:
                os.write(self.fd, struct.pack('<IIH', 14, struct.unpack_from('<I', e, 4)[0], 5))

    def report(self, data):
        os.write(self.fd, struct.pack('<IH', 12, len(data))+data)

    def close(self):
        os.write(self.fd, struct.pack('<I', 1))  # UHID_DESTROY. A reader still holds the file.


class Pad(Hid):
    """Contacts in millimetres on the 124 x 68 mm surface."""
    def __init__(self):
        super().__init__('Touch')
        self.at, self.button = {}, 0

    def frame(self, seconds=.008):
        body = bytearray([0x19, self.button])
        last = getattr(self, 'last', {})
        rows = [(1, i, p) for i, p in self.at.items()]+[(0, i, p) for i, p in last.items() if i not in self.at]
        for tip, i, (x, y) in (rows+[(0, 0, (0, 0))]*3)[:3]:
            body += struct.pack('<BBHH', tip*7, i, int(x*2879/124), int(y*1799/68))
        self.report(bytes(body)+bytes([len(rows)]))
        self.last = dict(self.at)
        time.sleep(seconds)

    def down(self, *points):
        self.at = {i+1: p for i, p in enumerate(points)}
        self.frame()

    def slide(self, dx, dy, steps=15, only=None):
        for _ in range(steps):
            self.at = {i: (x+dx/steps, y+dy/steps) if only in (None, i) else (x, y) for i, (x, y) in self.at.items()}
            self.frame()

    def up(self):
        self.at = {}
        self.frame()

    def tap(self, *points):
        self.down(*points)
        time.sleep(.03)
        self.up()


class Evdev:
    """Built-in nodes and mice through uinput."""
    def __init__(self, name, bus, keys=(), rel=(), absolute=(), prop=None):
        self.fd = os.open('/dev/uinput', os.O_WRONLY)
        for request, codes in ((0x40045565, keys), (0x40045566, rel), (0x40045567, [a for a, _ in absolute])):
            if codes:
                fcntl.ioctl(self.fd, 0x40045564, {0x40045565: 1, 0x40045566: 2, 0x40045567: 3}[request])
            for c in codes:
                fcntl.ioctl(self.fd, request, c)
        if prop is not None:
            fcntl.ioctl(self.fd, 0x4004556e, prop)
        top = [0]*64
        for a, m in absolute:
            top[a] = m
        os.write(self.fd, struct.pack('<80s4HI64i64i64i64i', name.encode(), bus, 1, 1, 1, 0, *top, *[0]*192))
        fcntl.ioctl(self.fd, 0x5501)

    def send(self, *events):
        for t, c, v in (*events, (0, 0, 0)):
            os.write(self.fd, struct.pack('<qqHHi', 0, 0, t, c, v))
        time.sleep(.01)


class Pointer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.mkdir('/tmp/yd', 0o700)
        cls.screen = Evdev('NVTCapacitiveTouchScreen', 0x1c, keys=[0x14a],
                           absolute=[(0x2f, 9), (0x35, 28799), (0x36, 17999), (0x39, 65535)], prop=1)
        cls.up, cls.dn = Evdev('gpio-keys', 0x19, keys=[115]), Evdev('pmic_resin', 0, keys=[114])
        # Before the start: the cover is docked, as after a normal boot.
        cls.keys, cls.legacy, cls.more = Hid('Keyboard'), Hid('Mouse'), Hid('Consumer')
        cls.pad = Pad()
        time.sleep(1.5)
        cls.log = open('/tmp/display.log', 'w+')
        cls.display = sp.Popen([BUILD/'display', '/tmp/yd/sock'], stdout=cls.log, stderr=sp.STDOUT)
        cls.guest = sp.Popen([BUILD/'guest', '/tmp/yd/sock'], stdout=sp.PIPE, text=True)
        cls.out = queue.Queue()
        threading.Thread(target=lambda: [cls.out.put(l.rstrip('\n')) for l in cls.guest.stdout], daemon=True).start()
        while cls.out.get(timeout=20) != 'ready':
            pass
        time.sleep(1)

    def got(self, wait=.25):
        time.sleep(wait)
        lines = []
        while not self.out.empty():
            lines.append(self.out.get())
        self.assertIsNone(self.display.poll(), Path('/tmp/display.log').read_text())
        return lines

    def setUp(self):
        self.pad.up()
        time.sleep(.35)
        self.got()

    def key(self, *usages, mod=0):
        self.keys.report(bytes([5, mod, 0, *usages, *[0]*(6-len(usages))]))
        time.sleep(.02)

    @staticmethod
    def tablet(lines):
        return [tuple(map(int, l.split()[1:4])) for l in lines if l.startswith('tablet')]

    @staticmethod
    def scrolls(lines):
        return [(int(a), int(b), c) for a, b, c in (l.split()[1:] for l in lines if l.startswith('scroll'))]

    def buttons(self, lines):
        seen = [t[0] for t in self.tablet(lines)]
        return [b for i, b in enumerate(seen) if not i or seen[i-1] != b]

    def test_01_devices(self):
        log = Path('/tmp/display.log').read_text()
        m = re.search(r'YUDI_TRACKPAD_READY event\d+ ([\d.]+) x ([\d.]+) mm', log)
        self.assertTrue(m, log)
        self.assertAlmostEqual(float(m[1]), 124, delta=3)
        self.assertAlmostEqual(float(m[2]), 68, delta=3)
        self.assertNotIn('YUDI_MOUSE_READY', log, 'legacy mouse of the cover must stay closed')

    def test_02_keyboard(self):
        self.key(4)
        self.key()
        self.key(6, mod=8)
        self.key()
        self.assertEqual([l for l in self.got() if l.startswith('keys')], ['keys 0 4', 'keys 0', 'keys 8', 'keys 8 6', 'keys 8', 'keys 0'])

    def test_03_pointer(self):
        def swipe(dx, dy, steps):
            self.pad.down((60, 34))
            start = self.got(.1)
            self.pad.slide(dx, dy, steps)
            self.pad.up()
            path = self.tablet(self.got())
            self.assertFalse(start, 'a resting finger is silent')
            self.assertEqual({p[0] for p in path}, {0}, 'moving never clicks')
            return path
        a = swipe(20, 0, 60)
        self.assertGreater(a[-1][1], a[0][1])
        self.assertLess(abs(a[-1][2]-a[0][2]), 60)
        b = swipe(0, -20, 10)
        self.assertLess(b[-1][2], b[0][2])
        back = swipe(-20, 0, 8)
        slow, fast = a[-1][1]-a[0][1], back[0][1]-back[-1][1]
        self.assertGreater(fast, slow*1.4, 'faster fingers reach further')
        # Every step is a small one: no jump on contact.
        self.assertLess(max(q[1]-p[1] for p, q in zip(a, a[1:])), 400)

    def test_04_taps(self):
        self.pad.tap((40, 30))
        self.assertEqual(self.buttons(self.got()), [1, 0])
        time.sleep(.3)
        self.pad.tap((40, 30), (60, 30))
        self.assertEqual(self.buttons(self.got()), [2, 0])
        # Held longer than a tap.
        self.pad.down((40, 30))
        time.sleep(.4)
        self.pad.up()
        self.assertEqual(self.got(), [])

    def test_05_press_and_drag(self):
        self.pad.down((60, 40))
        self.pad.button = 1
        self.pad.frame()
        self.pad.slide(20, 5)
        self.pad.button = 0
        self.pad.frame()
        first = self.got()
        self.assertEqual(self.buttons(first), [1, 0])
        path = self.tablet(first)
        self.assertGreater(path[-1][1]-path[0][1], 500)
        # The finger is still down and keeps steering, without the button.
        self.pad.slide(-10, 0)
        self.assertEqual(self.buttons(self.got()), [0])
        self.pad.up()
        self.assertEqual(self.got(), [])
        # Two fingers on the pad: secondary click.
        self.pad.down((50, 40), (70, 40))
        self.pad.button = 1
        self.pad.frame()
        self.pad.button = 0
        self.pad.frame()
        self.pad.up()
        self.assertEqual(self.buttons(self.got()), [2, 0])

    def test_06_tap_and_drag(self):
        self.pad.tap((60, 30))
        time.sleep(.05)
        self.pad.down((60, 30))
        self.pad.slide(15, 0)
        held = self.got()
        self.assertEqual(self.buttons(held), [1, 0, 1])
        self.pad.up()
        self.assertEqual(self.buttons(self.got()), [0])

    def test_07_scroll_with_inertia(self):
        self.pad.down((50, 50), (70, 50))
        self.pad.slide(0, -25, 12)
        self.pad.up()
        s = self.scrolls(self.got(3.5))
        phases = [p for _, _, p in s]
        self.assertEqual((phases[0], phases[-1], phases.count('began'), phases.count('ended')), ('began', 'ended', 1, 1), s)
        self.assertEqual(set(phases[1:-1]), {'changed'})
        # Fingers up: with natural scrolling the page goes further down.
        self.assertTrue(all(y >= 0 for _, y, _ in s) and all(x == 0 for x, _, _ in s), s)
        self.assertGreater(len(s), 60, 'no inertia')
        tail = [y for _, y, _ in s[-40:-1]]
        self.assertGreater(sum(tail[:10]), sum(tail[-10:]), 'inertia must fade')

    def test_08_scroll_that_stops(self):
        self.pad.down((50, 20), (70, 20))
        self.pad.slide(0, 15, 20)
        for _ in range(15):
            self.pad.frame()
        self.pad.up()
        s = self.scrolls(self.got(.6))
        self.assertTrue(all(y <= 0 for _, y, _ in s))
        self.assertLess(len(s), 26, 'inertia after the fingers had stopped')
        self.assertEqual(s[-1], (0, 0, 'ended'))
        # Touching the pad catches a moving page.
        self.pad.down((50, 50), (70, 50))
        self.pad.slide(0, -25, 10)
        self.pad.up()
        time.sleep(.1)
        self.pad.down((60, 30))
        self.got(.1)
        self.assertEqual(self.scrolls(self.got(.4)), [])
        self.pad.up()

    def test_09_scroll_sideways_and_locked(self):
        self.pad.down((40, 30), (60, 30))
        self.pad.slide(30, 3, 20)
        self.pad.up()
        s = self.scrolls(self.got(2.5))
        self.assertTrue(all(y == 0 for _, y, _ in s) and sum(x for x, _, _ in s) < -300, s)

    def test_10_three_fingers(self):
        for (dx, dy), usage in (((0, -20), 82), ((0, 20), 81), ((-25, 0), 79), ((25, 0), 80)):
            self.pad.down((40, 34), (60, 34), (80, 34))
            self.pad.slide(dx, dy)
            self.pad.up()
            keys = [l for l in self.got() if l.startswith('keys')]
            self.assertEqual(keys, ['keys 1', f'keys 1 {usage}', 'keys 1', 'keys 0'])

    def test_11_typing_is_not_disturbed(self):
        self.key(4)
        self.key()
        self.pad.down((60, 60))
        self.pad.slide(12, 0)
        self.pad.up()
        self.key(5)
        self.key()
        self.pad.tap((60, 60))
        self.assertEqual(self.tablet(self.got()), [])
        # Command-click right after pressing Command.
        self.key(mod=8)
        self.pad.tap((60, 40))
        self.assertEqual(self.buttons(self.got()), [1, 0])
        self.key()

    def test_12_resting_thumb(self):
        self.pad.down((60, 62), (60, 30))
        self.pad.slide(20, -5, 20, only=2)
        self.pad.up()
        lines = self.got()
        self.assertEqual(self.scrolls(lines), [])
        path = self.tablet(lines)
        self.assertGreater(path[-1][1]-path[0][1], 500)

    def test_13_unplugged_while_pressed(self):
        self.pad.down((60, 40))
        self.pad.button = 1
        self.pad.frame()
        self.assertEqual(self.buttons(self.got()), [1])
        self.pad.close()
        self.assertEqual(self.buttons(self.got(.6)), [0], 'button left pressed')
        type(self).pad = Pad()
        time.sleep(1)
        self.pad.tap((60, 40))
        self.assertEqual(self.buttons(self.got()), [1, 0])

    def test_14_screen_and_pad_share_the_pointer(self):
        # Raw portrait coordinates: right of the panel is large Y.
        self.screen.send((3, 0x2f, 0), (3, 0x39, 5), (3, 0x35, 14400), (3, 0x36, 13500))
        self.screen.send((3, 0x39, -1))
        path = self.tablet(self.got())
        self.assertEqual([p[0] for p in path], [1, 0])
        self.assertAlmostEqual(path[0][1], 32767*.75, delta=60)
        self.pad.down((60, 34))
        self.pad.slide(3, 0, 12)
        self.pad.up()
        moved = self.tablet(self.got())
        self.assertLess(abs(moved[0][1]-path[0][1]), 400, 'the pointer jumped')

    def test_15_bluetooth_mouse(self):
        mouse = Evdev('BT Mouse', 5, keys=[0x110, 0x111, 0x112], rel=[0, 1, 6, 8])
        time.sleep(1)
        self.got()
        mouse.send((2, 0, 40), (2, 1, 10))
        mouse.send((1, 0x111, 1))
        mouse.send((1, 0x111, 0))
        mouse.send((2, 8, -2))
        lines = self.got()
        self.assertEqual(self.buttons(lines), [0, 2, 0])
        self.assertIn('-2', [l.split()[4] for l in lines if l.startswith('tablet')])
        mouse.send((1, 0x110, 1))
        os.close(mouse.fd)
        self.assertEqual(self.buttons(self.got(.6)), [1, 0])

    def test_99_clean_exit(self):
        self.pad.down((60, 40))
        self.pad.button = 1
        self.pad.frame()
        self.got()
        self.display.terminate()
        self.assertEqual(self.display.wait(10), 0, Path('/tmp/display.log').read_text())
        time.sleep(.3)
        lines = []
        while not self.out.empty():
            lines.append(self.out.get())
        self.assertEqual(self.buttons(lines), [0], 'macOS would keep the button pressed')
        self.assertEqual(lines[-1], 'closed')


if __name__ == '__main__':
    unittest.main(argv=['x', '-v', *(f'Pointer.{n}' for a in sys.argv[2:] for n in a.split(',') if n)])
