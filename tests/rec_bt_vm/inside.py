# SPDX-License-Identifier: MIT
"""Runs inside the VM: a QCA6490 on the tablet's UART (uart/hs.c) that turns into a virtual controller.

inside.py BUILD [test names]. The chip model checks every firmware byte and the
UART rate, then relays H4 to btvirt. A pen and a keyboard are LE peripherals
spoken directly over btvirt, encrypted with the keys of an Android bond.
"""
import array
import fcntl
import glob
import json
import os
from pathlib import Path
import select
import shutil
import socket
import struct
import subprocess as sp
import sys
import termios
import threading
import time
import unittest

BUILD = Path(sys.argv[1])
Y, T = Path('/data/adb/yudi-bt'), Path('/tmp/yudi-bt')
FW = BUILD/'firmware'
TABLET = '7C:2A:DB:01:02:03'
SERVER = '/tmp/bt-server-bredrle'


def until(check, seconds, what=''):
    began = time.time()
    end = began+seconds
    while time.time() < end:
        v = check()
        if v:
            if time.time()-began > seconds/2:  # close to the limit: worth a look
                print(f'[{time.time()-began:.0f} s of {seconds}: {what or sys._getframe(1).f_lineno}]', end=' ', flush=True)
            return v
        time.sleep(.1)
    raise AssertionError(what+'\n'+''.join(f'== {p}\n{p.read_text(errors="replace")[-1500:]}' for p in T.glob('*.log')))


class Chip(threading.Thread):
    """Boot ROM first, the running firmware after HCI Reset."""
    ports = 0

    def __init__(self, board=0x8c, soc=0x400c0210, stuck_fast=False):
        super().__init__(daemon=True)
        self.port, wire = f'/dev/ttyHS{Chip.ports}', f'/dev/hs-chip{Chip.ports}'
        Chip.ports += 1
        until(lambda: os.path.exists(self.port) and os.path.exists(wire), 5, wire)
        self.master = os.open(wire, os.O_RDWR)
        self.board, self.soc, self.stuck_fast = board, soc, stuck_fast
        self.expect = 115200
        self.files, self.current, self.mode = [], b'', 0
        self.address = None
        self.link, self.log, self.bad = None, [], []
        self.start()

    def baud(self):
        return fcntl.ioctl(self.master, 0x4801)

    def dropped(self):
        """Bytes lost because the port slept."""
        return fcntl.ioctl(self.master, 0x4802)

    def send(self, b):
        os.write(self.master, b)

    def complete(self, op, params):
        self.send(bytes([4, 0x0e, 3+len(params), 1])+struct.pack('<H', op)+params)

    def rom(self, op, p):
        self.log.append((op, p[:1]))
        if op == 0xfc48:
            self.expect = {14: 3000000, 0: 115200}[p[0]]
            return
        if self.baud() != self.expect or (self.stuck_fast and self.expect != 115200):
            self.bad.append((op, self.baud()))
            self.send(b'\xff\x00\x80')
            return
        if op == 0xfc00 and p[0] == 0x19:
            if self.files or self.current:  # power was cycled
                self.files, self.current = [], b''
            self.complete(op, b'\0\x19\x0c'+struct.pack('<IHHI', 0xd, 0, 0x0201, self.soc))
        elif op == 0xfc00 and p[0] == 0x23:
            self.complete(op, b'\0\x23\x02'+struct.pack('>H', self.board if self.files else 0))  # the ROM does not know
        elif op == 0xfc00 and p[0] == 0x1e:
            assert p[1] == len(p)-2 <= 243
            self.current += p[2:]
            size = struct.unpack_from('<I', self.current)[0]
            if self.current[0] == 1:
                self.mode = self.current[14] if len(self.current) > 14 else 0
            done = len(self.current) == (size >> 8)+4
            if done or self.current[0] == 2 or not self.mode & 1:
                self.complete(op, b'\0\x1e')
            if done:
                self.files.append(self.current)
                self.current = b''
        elif op == 0x0c03:
            tags = dict(self.tags(self.files[-1]))
            self.address = tags[2]
            self.sleep, self.rate = tags[17][0] >> 7, tags[17][1]
            self.link = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.link.connect(SERVER)
            self.complete(op, b'\0')
        else:
            self.complete(op, b'\0')

    @staticmethod
    def tags(nvm):
        at = 4
        while at < len(nvm):
            tag, n = struct.unpack_from('<HH', nvm, at)
            yield tag, nvm[at+12:at+12+n]
            at += 12+n

    # Once its firmware runs, the controller sleeps on the wire like every one of
    # its family, whatever the parameter table says (tablet, 31 December 2026):
    # 0xfe tells that it goes to sleep, 0xfd asks the other side to wake up, every
    # 10 ms until 0xfc answers. What arrives while it sleeps is lost.
    IDLE = 0.5

    def nap(self, now):
        if self.link and not self.asleep and now-self.last > self.IDLE:
            self.send(b'\xfe')
            self.asleep, self.called = True, 0

    def say(self, now):
        """To the host, which has to be awake for it."""
        if self.waiting and self.asleep:
            if now-self.called >= 0.01:
                self.called = now
                self.send(b'\xfd')
        elif self.waiting:
            self.last = now
            self.send(self.waiting)
            self.waiting = b''

    def cycle(self):
        """What btpower.ko does on the tablet: back to the boot ROM."""
        self.cut = True
        until(lambda: not self.cut, 5, 'the controller kept its power')

    def run(self):
        buf = b''
        self.cut = False
        self.last, self.asleep, self.called, self.waiting, self.lost = time.monotonic(), False, 0, b'', 0
        while True:
            r, _, _ = select.select([self.master]+([self.link] if self.link else []), [], [], 0.005 if self.waiting else 0.1)
            now = time.monotonic()
            if self.cut:
                if self.link:
                    self.link.close()
                self.link, buf, self.waiting, self.asleep = None, b'', b'', False
                self.files, self.current, self.expect, self.cut = [], b'', 115200, False
                continue
            self.nap(now)
            if self.link in r:
                b = self.link.recv(4096)
                if not b:
                    return
                self.waiting += b
            self.say(now)
            if self.master not in r:
                continue
            got = os.read(self.master, 4096)
            if self.asleep:
                at = next((i for i, c in enumerate(got) if c in (0xfd, 0xfc)), len(got))
                self.lost += at
                got = got[at:]
            buf += got
            while buf:
                if self.link and buf[0] in (0xfc, 0xfd, 0xfe):
                    if buf[0] == 0xfd:
                        self.send(b'\xfc')
                    if buf[0] != 0xfe:
                        self.asleep, self.last = False, now
                    buf = buf[1:]
                    continue
                self.last = now
                head = {1: 4, 2: 5, 3: 4, 5: 5}.get(buf[0])
                if head is None:
                    self.bad.append(('framing', buf[:4]))
                    buf = b''
                    break
                if len(buf) < head:
                    break
                n = head+(struct.unpack_from('<H', buf, 3)[0] if buf[0] in (2, 5) else buf[3])
                if len(buf) < n:
                    break
                pkt, buf = buf[:n], buf[n:]
                op = struct.unpack_from('<H', pkt, 1)[0]
                if pkt[0] == 1 and self.link is None:
                    self.rom(op, pkt[4:])
                elif pkt[0] == 1 and op == 0x1009:
                    self.complete(op, b'\0'+self.address)
                else:
                    self.link.sendall(pkt)
            self.say(now)


PEN_MAP = bytes.fromhex('0600ff0901a1018505150026ff00750895 0e 0902 8102c0'.replace(' ', ''))
# The side keys, a keyboard of one key in report 2.
PEN_MAP += bytes.fromhex('05010906a10185020507150025ff190029ff750895018100c0')
KEY_MAP = bytes.fromhex('05010906a1018501050719e029e71500250175019508810295017508810195067508150025650507190029658100c0')


def aes(key, block):
    """One block of AES-128, for the pairing of a new device."""
    def times(a, b):
        r = 0
        while b:
            r ^= a if b & 1 else 0
            a, b = a << 1 ^ (0x11b if a & 0x80 else 0), b >> 1
        return r
    box = []
    for x in range(256):
        i = next((y for y in range(256) if times(x, y) == 1), 0)
        box.append(i ^ 0x63 ^ (i << 1 | i >> 7) & 255 ^ (i << 2 | i >> 6) & 255 ^ (i << 3 | i >> 5) & 255 ^ (i << 4 | i >> 4) & 255)
    w, c = [list(key[i:i+4]) for i in range(0, 16, 4)], 1
    for i in range(4, 44):
        x = list(w[-1])
        if i % 4 == 0:
            x = [box[v] for v in x[1:]+x[:1]]
            x[0] ^= c
            c = times(c, 2)
        w.append([a ^ b for a, b in zip(x, w[-4])])
    s = [a ^ b for a, b in zip(block, sum(w[:4], []))]
    for n in range(1, 11):
        s = [box[v] for v in s]
        s = [s[(i+4*(i % 4)) % 16] for i in range(16)]
        if n < 10:
            s = [times(s[i//4*4+i % 4], 2) ^ times(s[i//4*4+(i+1) % 4], 3) ^ s[i//4*4+(i+2) % 4] ^ s[i//4*4+(i+3) % 4] for i in range(16)]
        s = [a ^ b for a, b in zip(s, sum(w[4*n:4*n+4], []))]
    return bytes(s)


def e(key, block):
    return aes(key[::-1], block[::-1])[::-1]


def mix(a, b):
    return bytes(x ^ y for x, y in zip(a, b))


class Peripheral(threading.Thread):
    """A bonded HID-over-GATT device on its own virtual controller."""
    def __init__(self, name, pnp, report_map, report, ltk, io=None, look=0x3c1):
        """io: what a device that nobody knows yet can do for its pairing,
        2 has keys to type a number, 3 has nothing."""
        super().__init__(daemon=True)
        self.name_, self.ltk, self.io, self.look, self.digits, self.stk, self.failed = name, ltk, io, look, None, None, 0
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.connect(SERVER)
        self.buf, self.handle, self.encrypted, self.subscribed, self.wrong = b'', None, False, False, 0
        u = lambda v: struct.pack('<H', v)
        self.db = [  # handle, type, value
            (1, 0x2800, u(0x1800)), (2, 0x2803, b'\x02'+u(3)+u(0x2a00)), (3, 0x2a00, name.encode()),
            (4, 0x2800, u(0x180a)), (5, 0x2803, b'\x02'+u(6)+u(0x2a50)), (6, 0x2a50, b'\x01'+u(0x22)+u(pnp)+u(1)),
            (7, 0x2800, u(0x1812)), (8, 0x2803, b'\x02'+u(9)+u(0x2a4a)), (9, 0x2a4a, b'\x11\x01\x00\x03'),
            (10, 0x2803, b'\x02'+u(11)+u(0x2a4b)), (11, 0x2a4b, report_map),
            (12, 0x2803, b'\x12'+u(13)+u(0x2a4d)), (13, 0x2a4d, b'\0'), (14, 0x2902, b'\0\0'), (15, 0x2908, bytes([report, 1])),
            (16, 0x2803, b'\x04'+u(17)+u(0x2a4c)), (17, 0x2a4c, b'\0'),
            (18, 0x2803, b'\x12'+u(19)+u(0x2a4d)), (19, 0x2a4d, b'\0'), (20, 0x2902, b'\0\0'), (21, 0x2908, b'\x02\x01')]
        self.start()
        self.reset()

    def reset(self):
        """Also what is left of a link whose other end lost its power."""
        self.cmd(0x0c03)
        self.handle, self.encrypted, self.subscribed = None, False, False
        self.cmd(0x0c01, b'\xff'*8)
        self.cmd(0x2001, b'\xff'*8)
        self.cmd(0x0c6d, b'\x01\x00')
        self.address = self.cmd(0x1009)[1:7]
        self.advertise()

    def advertise(self):
        self.cmd(0x2006, struct.pack('<HHBBB6sBB', 0x20, 0x40, 0, 0, 0, bytes(6), 7, 0))
        data = b'\x02\x01\x06\x03\x03'+(b'\x12' if self.look >> 6 == 15 else b'\x4e')+b'\x18'+(b'\x03\x19'+struct.pack('<H', self.look) if self.io else b'')+bytes([len(self.name_)+1, 9])+self.name_.encode()
        self.cmd(0x2008, bytes([len(data)])+data.ljust(31, b'\0'))
        self.cmd(0x200a, b'\x01')

    def cmd(self, op, p=b''):
        self.answer = None
        self.want = op
        self.s.sendall(bytes([1])+struct.pack('<HB', op, len(p))+p)
        return until(lambda: self.answer, 5, hex(op))

    def att(self, b, channel=4):
        self.s.sendall(b'\x02'+struct.pack('<HHHH', self.handle, len(b)+4, len(b), channel)+b)

    def smp(self, b):
        """LE legacy pairing from the device's side, Core 5.3 Vol 3 Part H 2.3.5.5.
        The check is over the address that the chip tells the kernel, not
        the one btvirt has on the air."""
        if b[0] == 1:
            self.ask, self.reply = b, bytes([2, self.io, 0, 5 if self.io == 2 else 1, 16, 0, 1])
            self.mine = os.urandom(16)
            self.att(self.reply, 6)
        elif b[0] == 3:
            self.theirs = b[1:]
            threading.Thread(target=self.confirm, daemon=True).start()
        elif b[0] == 4:
            if self.c1(b[1:]) != self.theirs:
                self.failed += 1
                return self.att(b'\x05\x04', 6)
            self.stk = e(self.tk, b[1:9]+self.mine[:8])
            self.att(b'\x04'+self.mine, 6)
        elif b[0] == 5:
            self.failed += 1

    def c1(self, r):
        return e(self.tk, mix(e(self.tk, mix(r, b'\0\0'+self.ask+self.reply)), self.address+bytes.fromhex(TABLET.replace(':', ''))[::-1]+bytes(4)))

    def confirm(self):
        if self.io == 2:
            handle = self.handle
            while self.digits is None:
                if self.handle != handle:
                    return
                time.sleep(0.05)
        self.tk = struct.pack('<I12x', self.digits or 0)
        self.att(b'\x03'+self.c1(self.mine), 6)

    def notify(self, value, handle=13):
        self.att(b'\x1b'+struct.pack('<H', handle)+value)

    def request(self, r):
        op = r[0]
        err = lambda h, c: b'\x01'+bytes([op])+struct.pack('<HB', h, c)
        if op == 2:
            return b'\x03'+struct.pack('<H', 200)
        if op in (0x10, 0x08):
            a, b, t = struct.unpack_from('<HHH', r, 1)
            rows = [(h, k, v) for h, k, v in self.db if a <= h <= b and k == t]
            if not rows:
                return err(a, 0x0a)
            if op == 0x08:
                rows = [x for x in rows if len(x[2]) == len(rows[0][2])][:4]
                return b'\x09'+bytes([len(rows[0][2])+2])+b''.join(struct.pack('<H', h)+v[:180] for h, _, v in rows)
            ends = {1: 3, 4: 6, 7: 21}
            return b'\x11\x06'+b''.join(struct.pack('<HH', h, ends[h])+v for h, _, v in rows)
        if op == 0x06:
            a, b, t = struct.unpack_from('<HHH', r, 1)
            rows = [h for h, k, v in self.db if a <= h <= b and k == t and v == r[7:]]
            return b'\x07'+b''.join(struct.pack('<HH', h, {1: 3, 4: 6, 7: 21}[h]) for h in rows) if rows else err(a, 0x0a)
        if op == 0x04:
            a, b = struct.unpack_from('<HH', r, 1)
            rows = [(h, k) for h, k, _ in self.db if a <= h <= b][:30]
            return b'\x05\x01'+b''.join(struct.pack('<HH', *x) for x in rows) if rows else err(a, 0x0a)
        if op in (0x0a, 0x0c):
            h = struct.unpack_from('<H', r, 1)[0]
            at = struct.unpack_from('<H', r, 3)[0] if op == 0x0c else 0
            v = [v for x, _, v in self.db if x == h]
            if not v:
                return err(h, 0x01)
            if 7 < h and not self.encrypted:
                return err(h, 0x05)
            return bytes([op+1])+v[0][at:at+199]
        if op in (0x12, 0x52):
            h = struct.unpack_from('<H', r, 1)[0]
            if h == 14:
                if not self.encrypted:
                    return err(h, 0x05)
                self.subscribed = r[3] & 1
            if h == 20:
                self.keys = r[3] & 1
            return b'\x13' if op == 0x12 else None
        return err(1, 0x06) if op & 1 == 0 else None

    def run(self):
        while True:
            try:
                b = self.s.recv(4096)
            except OSError:
                return
            if not b:
                return
            self.buf += b
            while len(self.buf) >= 3:
                kind = self.buf[0]
                n = 3+self.buf[2] if kind == 4 else 5+struct.unpack_from('<H', self.buf, 3)[0] if len(self.buf) >= 5 else 1 << 30
                if len(self.buf) < n:
                    break
                p, self.buf = self.buf[:n], self.buf[n:]
                self.event(p) if kind == 4 else self.data(p)

    def data(self, p):
        size, cid = struct.unpack_from('<HH', p, 5)
        if cid == 4:
            a = self.request(p[9:9+size])
            if a:
                self.att(a)
        elif cid == 6 and self.io:
            self.smp(p[9:9+size])

    def event(self, p):
        e, d = p[1], p[3:]
        if e == 0x0e and struct.unpack_from('<H', d, 1)[0] == self.want:
            self.answer = d[3:]
        elif e == 0x3e and d[0] in (1, 0x0a) and d[1] == 0:
            self.handle, self.stk, self.digits = struct.unpack_from('<H', d, 2)[0], None, None
        elif e == 0x3e and d[0] == 5:
            h, rand, ediv = struct.unpack_from('<HQH', d, 1)
            self.asked = (rand, ediv)
            self.s.sendall(bytes([1])+struct.pack('<HBH', 0x201a, 18, h)+(self.ltk if rand or not self.stk else self.stk))
        elif e == 0x08:
            self.encrypted = d[0] == 0 and d[3] != 0
            self.wrong += d[0] != 0
            if self.stk and self.encrypted and self.asked[0] == 0:  # and what both keep
                self.att(b'\x06'+self.ltk, 6)
                self.att(b'\x07'+struct.pack('<HQ', 0xbeef, 0x1122334455667788), 6)
        elif e == 0x05:
            self.handle, self.encrypted, self.subscribed = None, False, False


def android(*devices):
    text = f'[Info]\nFileSource = x\n\n[Adapter]\nAddress = {TABLET.lower()}\nName = Pad\n'
    for p, rand, ediv in devices:
        a = ':'.join(f'{b:02x}' for b in reversed(p.address))
        penc = p.ltk+struct.pack('<QHBB', rand, ediv, 2, 16)
        text += (f'\n[{a}]\nName = {p.name_}\nDevType = 2\nAddrType = 0\nLE_KEY_PENC = {penc.hex()}\n'
                 'Service = 00001800-0000-1000-8000-00805f9b34fb 00001812-0000-1000-8000-00805f9b34fb \n')
    # A phone and a device without keys must not be taken over.
    text += '\n[11:22:33:44:55:66]\nName = Phone\nLinkKey = 00112233445566778899aabbccddeeff\nLinkKeyType = 5\nService = 0000110a-0000-1000-8000-00805f9b34fb \n'
    Path('/tmp/bt_config.conf').write_text(text+'\n[11:22:33:44:55:77]\nName = Seen\nService = 00001812-0000-1000-8000-00805f9b34fb \n')


class Bluetooth(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shutil.rmtree('/var/lib/bluetooth', ignore_errors=True)
        for f in ('passwd', 'group', 'nsswitch.conf', 'dbus-1', 'bluetooth', 'machine-id'):
            if os.path.exists('/etc/'+f):  # none of these exist in a recovery
                shutil.rmtree('/etc/'+f) if os.path.isdir('/etc/'+f) else os.unlink('/etc/'+f)
        os.makedirs('/system/bin', exist_ok=True)
        os.symlink(shutil.which('mksh'), '/system/bin/sh')
        gp = Path('/system/bin/getprop')
        gp.write_text('#!/bin/sh\ncase "$1" in ro.product.device) echo yudi ;; init.svc.recovery) echo running ;; twrp.user.0.decrypt) echo 1 ;; ro.boot.slot_suffix) echo _a ;; esac\n')
        gp.chmod(0o755)
        os.environ['PATH'] = '/system/bin:'+os.environ['PATH']

    def setUp(self):
        shutil.rmtree(Y, ignore_errors=True)
        shutil.copytree(BUILD/'yudi-bt', Y)
        for f in (Y/'yudi-bt', Y/'run/ld-linux-aarch64.so.1'):
            f.chmod(0o644)  # pushed from Windows
        for f in ('/tmp/mipp_pen0', '/tmp/touch', '/tmp/heard'):
            Path(f).write_bytes(b'')
        self.closing = []
        # A new one for each test: it takes sixteen devices in its life.
        Path(SERVER).unlink(missing_ok=True)
        self.virt = sp.Popen(['btvirt', '-s'], stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        until(lambda: os.path.exists(SERVER), 10, 'btvirt')

    def tearDown(self):
        self.sh('stop')
        for s in self.closing:
            s.close()
        self.virt.kill()
        self.virt.wait()

    def sh(self, *a, ok=None, **env):
        r = sp.run(['/system/bin/sh', Y/'yudi-bt.sh', *a], capture_output=True, text=True, timeout=120, env=dict(os.environ, **env))
        if ok is not None:
            self.assertEqual(r.returncode == 0, ok, r.stdout+r.stderr)
        return r.stdout+r.stderr

    @staticmethod
    def env(chip, firmware=FW):
        return dict(os.environ, YUDI_BT_FIRMWARE=str(firmware), YUDI_BT_ARGS=f'--port {chip.port} --power= '
                    '--android /tmp/bt_config.conf --pen /tmp/mipp_pen0 --touch /tmp/touch '+('' if (Y/'native').exists() else '--pen-listen /tmp/heard --pen-state /tmp/pen.json'))

    def up(self, chip, ok=True, firmware=FW):
        return self.sh('start', ok=ok, **self.env(chip, firmware))

    def peripheral(self, *a):
        p = Peripheral(*a)
        self.closing.append(p.s)
        return p

    def test_0_real_touch_node(self):
        r = sp.run([BUILD/'yudi-bt.test', '-test.run', 'RealGlass', '-test.v'], capture_output=True, text=True)
        self.assertIn('--- PASS: TestRealGlass', r.stdout, r.stdout+r.stderr)

    def test_1_firmware_is_exact(self):
        android()
        chip = Chip()
        out = self.up(chip)
        self.assertIn('已启动', out)
        self.assertEqual(chip.bad, [])
        patch, nvm = chip.files
        self.assertEqual(patch, (FW/'hpbtfw21.tlv').read_bytes())
        stock = (FW/'hpnv21.b8c').read_bytes()
        changed = {t for (t, a), (_, b) in zip(Chip.tags(stock), Chip.tags(nvm)) if a != b}
        self.assertEqual((len(nvm), changed), (len(stock), {2, 17}))
        self.assertEqual((chip.sleep, chip.rate), (1, 14))
        self.assertEqual(chip.address[::-1].hex(':').upper(), TABLET)
        self.assertIn('nvm=hpnv21.b8c baud=3000000', self.sh('status', ok=True))
        self.assertIn(TABLET, sp.run(['hciconfig', '-a'], capture_output=True, text=True).stdout)
        self.assertNotIn('Phone', self.sh('status'))
        self.assertEqual(list((Y/'state'/TABLET).glob('11:*')), [])

    def test_2_variants_and_missing_files(self):
        android()
        chip = Chip(board=0x5a5a, soc=0x400c1211)
        self.assertIn('已启动', self.up(chip))
        self.assertIn('nvm=hpnv21g.bin' if (FW/'hpnv21g.bin').exists() else 'nvm=hpnv21.bin', self.sh('status'))
        self.sh('stop')
        self.assertIn('hpbtfw21.tlv', self.up(Chip(), ok=False, firmware='/tmp'))
        self.assertIn('未运行', self.sh('status'))

    def test_3_falls_back_to_the_slow_rate(self):
        android()
        chip = Chip(stuck_fast=True)
        # The model has no power pin: the second try finds it at its boot rate.
        threading.Thread(target=lambda: (until(lambda: chip.bad, 30), time.sleep(1), setattr(chip, 'expect', 115200)), daemon=True).start()
        out = self.up(chip)
        self.assertIn('已启动', out)
        self.assertEqual(chip.rate, 0)
        self.assertIn('baud=115200', self.sh('status'))

    # btvirt handles one encrypted LE link per controller, so one device each.
    def test_4_pen_pressure(self):
        pen = self.peripheral('Focus Pen', 0x4d80, PEN_MAP, 5, bytes(range(16)))
        android((pen, 0, 0))  # LE Secure Connections
        self.up(Chip())
        until(lambda: pen.subscribed, 60, 'pen did not connect')
        self.assertEqual((pen.wrong, pen.asked), (0, (0, 0)))
        self.assertIn('Focus Pen', self.sh('status').split('已连接')[1])
        until(lambda: 'YUDI_PEN_CONNECTED Focus Pen' in (T/'radio.log').read_text(), 20, 'pen')
        # Every report reaches the touch driver byte for byte.
        stroke = [bytes([p & 255, p >> 8])+bytes(range(12)) for p in (1, 900, 4095, 8191, 0)]
        for r in stroke:
            pen.notify(r)
        until(lambda: Path('/tmp/mipp_pen0').read_bytes() == b''.join(b'\x05'+r for r in stroke), 10, 'pressure')
        # What the native mode hears on the wire is what the kernel's hidraw gives.
        heard = lambda: Path('/tmp/heard').read_bytes()
        until(lambda: heard() == Path('/tmp/mipp_pen0').read_bytes(), 5, 'heard something else')
        # The side keys: two for the pen's own buttons, the third stays a key.
        until(lambda: getattr(pen, 'keys', 0), 10, 'side keys')
        held = lambda: Path('/tmp/yudi-pen-keys').read_bytes()
        nodes = [os.open('/dev/input/'+os.path.basename(e), os.O_RDONLY | os.O_NONBLOCK) for e in glob.glob('/sys/class/input/event*')
                 if Path(e, 'device/id/product').read_text().strip() == '4d80']
        for code, state in ((0x4e, 1), (0, 0), (0x4b, 2), (0, 0), (0x6e, 0), (0, 0)):
            pen.notify(bytes([code]), 19)
            until(lambda: held() == bytes([state]), 10, f'side key {code:#x}')
            time.sleep(0.2)
        seen = []
        for n in nodes:
            try:
                seen += [(c, v) for _, _, t, c, v in struct.iter_unpack('qqHHi', os.read(n, 24*64)) if t == 1 and v < 2]
            except BlockingIOError:
                pass
            os.close(n)
        self.assertEqual(seen, [(0x14b, 1), (0x14b, 0), (0x14c, 1), (0x14c, 0), (189, 1), (189, 0)])  # no page keys
        pen.notify(b'\x4e', 19)
        until(lambda: held() == b'\1', 10, 'held when it leaves')
        # Out of range in mid stroke: no pressure is left behind, then back again.
        pen.notify(stroke[2])
        pen.s.sendall(bytes([1])+struct.pack('<HBHB', 0x0406, 3, pen.handle, 0x13))
        until(lambda: 'YUDI_PEN_GONE' in (T/'radio.log').read_text(), 20, 'pen gone')
        self.assertTrue(Path('/tmp/mipp_pen0').read_bytes().endswith(b'\x05\x00\x00'))
        self.assertEqual(held(), b'\0')
        until(lambda: pen.handle is None, 10)
        pen.advertise()
        until(lambda: (T/'radio.log').read_text().count('YUDI_PEN_CONNECTED') == 2, 60, 'pen did not come back')
        # The second time BlueZ asks the pen nothing: the numbers are remembered.
        before = len(heard())
        for r in stroke:
            pen.notify(r)
        until(lambda: heard()[before:] == b''.join(b'\x05'+r for r in stroke), 10, 'not heard after the return')
        self.assertEqual(json.loads(Path('/tmp/pen.json').read_text()), {'0-'+':'.join(f'{b:02X}' for b in reversed(pen.address)): {'model': 'Focus Pen', 'reports': {'13': 5, '19': 2}}})

    def test_6_keyboard(self):
        keys = self.peripheral('Some Keyboard', 0x5080, KEY_MAP, 1, bytes(range(100, 116)))
        android((keys, 0x1122334455667788, 0xbeef))  # legacy pairing
        chip = Chip()
        self.up(chip)
        until(lambda: keys.subscribed, 60, 'keyboard did not connect')
        self.assertEqual((keys.wrong, keys.asked), (0, (0x1122334455667788, 0xbeef)))

        # The node that the REC display takes as a Bluetooth keyboard.
        def node():
            for e in glob.glob('/sys/class/input/event*'):
                read = lambda n: Path(e, 'device', n).read_text().strip()
                if read('name') == 'Some Keyboard' and read('id/bustype') == '0005':
                    return '/dev/input/'+os.path.basename(e)
        with open(until(node, 20, 'keyboard node'), 'rb', buffering=0) as f:
            os.set_blocking(f.fileno(), False)
            keys.notify(b'\x08\x00\x06\x00\x00\x00\x00\x00')  # Command-C
            keys.notify(bytes(8))
            seen = []

            def pressed():
                for _, _, t, c, v in struct.iter_unpack('qqHHi', f.read(24*64) or b''):
                    if t == 1:
                        seen.append((c, v))
                return len(seen) >= 4
            until(pressed, 10, f'keys, {chip.dropped()} bytes lost while the UART slept')
            self.assertEqual(sorted(seen), [(46, 0), (46, 1), (125, 0), (125, 1)])
            # Both the controller and the port have gone to sleep by now.
            for _ in range(2):
                time.sleep(3)
                seen.clear()
                keys.notify(b'\x08\x00\x06\x00\x00\x00\x00\x00')
                keys.notify(bytes(8))
                until(pressed, 5, 'keys after a pause')
        self.assertEqual(Path('/tmp/mipp_pen0').read_bytes(), b'')
        # Idle for longer than the port stays awake by itself, then a key.
        time.sleep(1)
        self.assertEqual(chip.dropped(), 0, 'the UART slept')
        self.assertEqual((chip.lost, chip.bad), (0, []), 'said to a controller that slept')
        self.sh('stop', ok=True)
        self.assertRegex((T/'radio.log').read_text(), r'YUDI_BT_LINK wakes=[1-9]\d* calls=[1-9]\d* silent=0 broken=0 first=\n')

    def test_7_keyboard_comes_back(self):
        """It goes to sleep or out of reach, and returns without a command here."""
        keys = self.peripheral('Some Keyboard', 0x5080, KEY_MAP, 1, bytes(range(100, 116)))
        android((keys, 0x1122334455667788, 0xbeef))
        self.up(Chip())
        until(lambda: keys.subscribed, 60, 'keyboard did not connect')
        for pause in (2, 20):
            keys.s.sendall(bytes([1])+struct.pack('<HBHB', 0x0406, 3, keys.handle, 0x13))  # it hangs up
            until(lambda: keys.handle is None, 10, 'the link stayed')
            time.sleep(pause)
            self.assertIsNone(keys.handle)
            keys.advertise()
            until(lambda: keys.subscribed, 30, f'did not return after {pause} s')
            self.assertEqual(keys.wrong, 0)

            def node():
                for e in glob.glob('/sys/class/input/event*'):
                    if Path(e, 'device/name').read_text().strip() == 'Some Keyboard':
                        return '/dev/input/'+os.path.basename(e)
            with open(until(node, 20, 'keyboard node'), 'rb', buffering=0) as f:
                os.set_blocking(f.fileno(), False)
                keys.notify(b'\x00\x00\x04\x00\x00\x00\x00\x00')
                keys.notify(bytes(8))
                seen = []

                def pressed():
                    seen.extend((c, v) for _, _, t, c, v in struct.iter_unpack('qqHHi', f.read(24*64) or b'') if t == 1)
                    return len(seen) >= 2
                until(pressed, 10, 'keys after the return')
                self.assertEqual(seen, [(30, 1), (30, 0)])

    def test_8_a_dead_part_is_replaced(self):
        keys = self.peripheral('Some Keyboard', 0x5080, KEY_MAP, 1, bytes(range(100, 116)))
        android((keys, 0x1122334455667788, 0xbeef))
        log = open('/tmp/keep.log', 'w+')
        chip = Chip()
        keeper = sp.Popen(['/system/bin/sh', Y/'yudi-bt.sh', 'keep'], stdout=log, stderr=log,
                          env=dict(self.env(chip), YUDI_BT_CHECK='1'), start_new_session=True)
        said = lambda: Path('/tmp/keep.log').read_text()
        try:
            for n, name in enumerate(('bluetoothd', 'radio')):
                until(lambda: keys.subscribed and said().count('已启动') > n, 60, 'keyboard did not connect')
                os.kill(int((T/(name+'.pid')).read_text()), 9)
                until(lambda: 'YUDI_BT_LOST '+name in said(), 20, 'the loss of '+name+' went unnoticed')
                until(lambda: not (T/'radio.pid').exists(), 20, 'the radio was not taken down')
                chip.cycle()
                keys.reset()
                until(lambda: f'YUDI_BT_RESTARTED left={2-n}' in said(), 60, 'not restarted after the loss of '+name)
            until(lambda: keys.subscribed, 60, 'keyboard did not return')
            # Stopped on purpose: it stays down and nobody is left behind.
            self.sh('stop', ok=True)
            self.assertEqual(keeper.wait(20), 0, said())
            self.assertFalse(any(Path(f'/proc/{p.read_text().strip()}').exists() for p in T.glob('*.pid')))
        except AssertionError as e:
            raise AssertionError(f'{e}\n== keep, {keeper.poll()}\n{said()}')
        finally:
            if keeper.poll() is None:
                keeper.kill()
            log.close()

    def test_9_macos_owns_the_chip(self):
        """The wire of xnu.ko, with this test where macOS would be."""
        pen = self.peripheral('Focus Pen', 0x4d80, PEN_MAP, 5, bytes(range(16)))
        android((pen, 0x1122334455667788, 0xbeef))
        Path('/tmp/pen.json').unlink(missing_ok=True)
        self.assertIn('macOS', self.sh('native', 'on'))
        self.up(Chip())
        self.assertFalse((T/'bus').exists())
        g = os.open('/dev/xnu-guest', os.O_RDWR)
        address = array.array('B', bytes(6))
        self.assertGreater(fcntl.ioctl(g, 1, address, True), 0)
        # Another host than Android is, in the last place of the address.
        self.assertEqual(bytes(address), bytes.fromhex(TABLET.replace(':', ''))[:5]+bytes([int(TABLET[-2:], 16) ^ 0x80]))
        buf, got = b'', []

        def take(match, what, seconds=15):
            nonlocal buf
            def one():
                nonlocal buf
                try:
                    buf += os.read(g, 4096)
                except BlockingIOError:
                    pass
                while len(buf) >= 5:
                    n = 3+buf[2] if buf[0] == 4 else 5+struct.unpack_from('<H', buf, 3)[0]
                    if len(buf) < n:
                        break
                    got.append(buf[:n])
                    buf = buf[n:]
                for i, p in enumerate(got):
                    if match(p):
                        return got.pop(i)
            return until(one, seconds, what)

        def command(op, p=b''):
            os.write(g, struct.pack('<BHB', 1, op, len(p))+p)
            return take(lambda x: x[0] == 4 and (x[1] == 0x0e and x[4:6] == struct.pack('<H', op) or x[1] == 0x0f and x[5:7] == struct.pack('<H', op)), hex(op))
        for op, p in ((0x0c03, b''), (0x0c01, b'\xff'*8), (0x2001, b'\xff'*8), (0x200d, struct.pack('<HHBB6sBHHHHHH', 96, 96, 0, 0, pen.address, 0, 24, 40, 0, 42, 0, 0))):
            command(op, p)
        link = struct.unpack_from('<H', take(lambda x: x[0] == 4 and x[1] == 0x3e and x[3] in (1, 10), 'no link'), 5)[0]
        command(0x2019, struct.pack('<HQH', link, 0x1122334455667788, 0xbeef)+pen.ltk)
        take(lambda x: x[0] == 4 and x[1] == 8, 'not encrypted')

        def att(q):
            os.write(g, struct.pack('<BHHHH', 2, link, len(q)+4, len(q), 4)+q)
            return take(lambda x: x[0] == 2 and x[9] != 0x1b, 'no answer to '+q.hex())[9:]
        # The order of any host: characteristics, what is between them, the values.
        at = 1
        while (a := att(struct.pack('<BHHH', 8, at, 0xffff, 0x2803)))[0] == 9:
            at = struct.unpack_from('<H', a, len(a)-a[1])[0]+1
        att(struct.pack('<BHH', 4, 1, 0xffff))
        for h in (6, 15, 21):
            att(struct.pack('<BH', 10, h))
        until(lambda: 'YUDI_PEN_CONNECTED Focus Pen' in (T/'radio.log').read_text(), 10, 'the pen was not recognised')
        att(b'\x12\x0e\0\1\0')
        stroke = [bytes([p & 255, p >> 8])+bytes(range(12)) for p in (1, 900, 4095, 0)]
        for r in stroke:
            pen.notify(r)
        pen.notify(b'\x4e', 19)
        pen.notify(b'\x6e', 19)
        until(lambda: Path('/tmp/mipp_pen0').read_bytes() == b''.join(b'\x05'+r for r in stroke), 10, 'pressure')
        # macOS gets the third key and nothing of what belongs to the panel.
        self.assertEqual(take(lambda x: x[0] == 2, 'third key')[9:], b'\x1b\x13\0\x6e')
        self.assertEqual([x for x in got if x[0] == 2], [])
        pen.s.sendall(bytes([1])+struct.pack('<HBHB', 0x0406, 3, pen.handle, 0x13))
        until(lambda: 'YUDI_PEN_GONE' in (T/'radio.log').read_text(), 10, 'pen gone')
        self.assertIn('由 macOS 控制', self.sh('status'))
        # Back to the other way: Android's bond is as it was.
        self.sh('stop')
        self.assertEqual(fcntl.ioctl(g, 1, address, True), 0)
        os.close(g)
        self.sh('native', 'off')
        self.up(Chip())
        pen.reset()
        until(lambda: pen.subscribed, 60, 'the pen does not know the tablet any more')

    def test_5_stop_and_restart_keep_bonds(self):
        pen = self.peripheral('Focus Pen', 0x4d80, PEN_MAP, 5, bytes(range(16)))
        android((pen, 0, 0))
        self.up(Chip())
        until(lambda: pen.subscribed, 60, 'first')
        self.sh('stop', ok=True)
        self.assertFalse(any(T.glob('*.pid')))
        until(lambda: pen.handle is None, 20, 'link survived')
        pen.advertise()
        Path('/tmp/bt_config.conf').write_text(f'[Adapter]\nAddress = {TABLET}\n')  # bond now lives in state/
        # As init runs it: in the foreground, taken down by a signal.
        chip = Chip()
        # From a launch kit, which has the program but neither BlueZ nor the bonds.
        kit = Path('/tmp/kit/rec')
        kit.mkdir(parents=True)
        for name in ('yudi-bt', 'yudi-bt.sh'):
            shutil.copy(Y/name, kit)
        p = sp.Popen(['/system/bin/sh', kit/'yudi-bt.sh', 'run'], stdout=sp.DEVNULL, env=dict(self.env(chip), YUDI_BT_HOME=str(Y)))
        until(lambda: pen.subscribed, 60, 'second')
        self.assertIsNone(p.poll())
        p.terminate()
        self.assertEqual(p.wait(20), 0)
        self.assertFalse(any(T.glob('*.pid')))
        until(lambda: pen.handle is None, 20, 'link survived init')


if __name__ == '__main__':
    unittest.main(argv=['x', '-v', *(f'Bluetooth.{n}' for a in sys.argv[2:] for n in a.split(',') if n)])
