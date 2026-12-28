#!/usr/bin/env python3
"""FILE-5. Real slirp, Perl and host transfer agent. Synthetic peer TCP only."""
from pathlib import Path
import hashlib
import os
import runpy
import socket
import struct
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("YUDI_FLOW_OUT", ROOT / "out/rec-files-flow"))
LINK = runpy.run_path(str(ROOT / "tests/test_fox_file_link.py"))
ONCE = runpy.run_path(str(ROOT / "tests/test_fox_file_once.py"))
CLIENT, FROM, TO = (LINK[name] for name in ("CLIENT", "FROM", "TO"))
IDLE, WAIT, OPEN, DRAIN, CONFIRMED, REVOKED, FAILED = range(7)
MASK = 0xffffffff
DATA = "演示 · 中文草稿\n".encode() + bytes(range(256))*290
CHANGED = DATA + b"\x00" + "访客编辑后导出\n".encode()


def runner(binary):
    if not os.getenv("QEMU_AARCH64"):
        return [binary]
    lib = Path(os.environ["YUDI_RADIO_LIBS"]).resolve()
    return [os.environ["QEMU_AARCH64"], lib / "ld-linux-aarch64.so.1", "--library-path", lib, binary]


@unittest.skipUnless(os.getenv("YUDI_FLOW_FIXTURE") and os.getenv("YUDI_EXCHANGE_ARM64"),
                     "run the local FILE-5 build script")
class FlowPeer(unittest.TestCase):
    guest_log = b"FILE4 confirmed\n"
    # Share FILE-4's authorization and synthetic-dialog harness, not its tests.
    start = ONCE["Once"].start
    check_status = ONCE["Once"].check_status
    put = staticmethod(ONCE["Once"].put)

    def setUp(self):
        OUT.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=OUT)
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.link = self.dir / "selected.sock"
        self.inbox = self.dir / "inbox"
        self.inbox.mkdir(mode=0o700)
        self.src = self.dir / "演示草稿.bin"
        self.src.write_bytes(DATA)
        self.dst = self.inbox / "导出的新副本.bin"
        self.binary = os.environ["YUDI_EXCHANGE_ARM64"]
        self.arm = bool(os.getenv("QEMU_AARCH64"))
        self.eth, tx = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.ctl, ctl = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.eth.settimeout(5)
        self.ctl.settimeout(5)
        self.generation = 0
        with tx, ctl:
            args = runner(os.environ["YUDI_FLOW_FIXTURE"])
            private = os.open(self.dir, os.O_DIRECTORY | os.O_RDONLY)
            try:
                self.net = subprocess.Popen(ONCE["command"](ctl.fileno(), private, args),
                                            stdin=tx, cwd=OUT, pass_fds=(ctl.fileno(), private))
            finally:
                os.close(private)
        self.addCleanup(self.finish)
        self.port = 49000
        self.configure()
        self.assertEqual(self.control("S"), IDLE)

    def configure(self):
        self.eth.send(LINK["DISCOVER"]())
        self.assertEqual(self.eth.recv(2048)[58:62], FROM)
        self.address(CLIENT, FROM)

    def address(self, client, addr):
        self.client, self.addr = client, addr
        self.eth.send(b"\xff"*6 + client + bytes.fromhex("0806 0001 0800 0604 0001") +
                      client + addr + bytes(6) + TO + bytes(18))
        arp = self.eth.recv(2048)
        self.assertEqual(arp[20:22], b"\x00\x02")
        self.mac = arp[22:28]
        self.assertEqual(self.mac, b"RU"+TO)

    def finish(self):
        self.ctl.close()
        self.net.terminate()
        try:
            self.assertEqual(self.net.wait(timeout=3), 0)
        finally:
            if self.net.poll() is None:
                self.net.kill()
                self.net.wait()
            self.eth.close()

    def control(self, op, ms=10000):
        deadline = 0
        if op == "G":
            self.generation += 1
            deadline = time.clock_gettime_ns(time.CLOCK_BOOTTIME)//1000000 + ms
        self.ctl.send(struct.pack("!cIQ", op.encode(), self.generation, deadline))
        echo, phase, generation = struct.unpack("!cBI", self.ctl.recv(128))
        self.assertEqual((echo.decode(), generation), (op, self.generation))
        return phase

    def await_state(self, phase):
        deadline = time.monotonic()+2
        while True:
            state = self.control("S")
            if state == phase:
                return
            if time.monotonic() >= deadline:
                self.fail(f"phase {state}, expected {phase}")
            time.sleep(.005)

    def frame(self, seq=1, ack=0, flags=2, data=b"", port=None, *, addr=None, client=None):
        src = addr or self.addr
        packet = bytearray(LINK["packet"](self.mac, seq & MASK, ack & MASK, flags, data,
                                        source=src,client=client or self.client))
        struct.pack_into("!H", packet, 34, port or self.port)
        struct.pack_into("!H", packet, 50, 0)
        checksum = LINK["check"](src + TO + struct.pack("!HH", 6, len(packet)-34) + packet[34:])
        struct.pack_into("!H", packet, 50, checksum)
        return packet

    def reject(self, packet):
        self.eth.send(packet)
        for _ in range(200):
            p = self.eth.recv(2048)
            if p == b"X":
                return
            if p == b"D":
                continue
            self.assertTrue(len(p) >= 54 and not (p[47] & 3) and
                            len(p)==34+4*(p[46]>>4),
                            f"unexpected {len(p)} byte reply, "
                            f"flags={hex(p[47]) if len(p)>47 else 'short'}")
        self.fail("expected drop")

    def connect(self):
        self.seq = MASK-200  # cover sequence wrap at the guest request
        self.eth.send(self.frame(seq=self.seq))
        sn, ack, flags, _ = LINK["recv_tcp"](self.eth,self.addr)
        self.seq += 1
        self.assertEqual((ack,flags & 18), (self.seq,18))
        self.assertEqual(self.control("S"),WAIT)
        self.ack = sn + 1
        self.eth.send(self.frame(self.seq,self.ack,16))
        self.await_state(OPEN)

    def guest(self, action, token, path):
        relay, child = socket.socketpair(socket.AF_UNIX)
        relay.settimeout(6)
        self.addCleanup(relay.close)
        with child:
            args = ["/usr/bin/perl", "-e", ONCE["GUEST"], ONCE["FILES"]/"choose.pl",
                    action, "--channel-fd"]
            p = subprocess.Popen(ONCE["command"](child.fileno(), -1, args),
                                 cwd=self.dir, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, pass_fds=(child.fileno(),))
        def cleanup():
            if p.poll() is None:
                p.kill()
                p.wait()
            for fd in (p.stdin, p.stdout, p.stderr):
                fd.close()
        self.addCleanup(cleanup)
        p.stdin.write(os.fsencode(path)+b"\n"+token+b"\n\n")
        p.stdin.close()
        return relay, p

    def push(self, data):
        for offset in range(0,len(data),1024):
            block = data[offset:offset+1024]
            self.eth.send(self.frame(self.seq, self.ack, 24, block))
            self.seq = (self.seq+len(block)) & MASK

    def transfer(self, download, *, old_port=0):
        host, token = self.start("send" if download else "receive", fd=True,
                                 arm=self.arm, ttl=12)
        self.assertEqual(len(token),16)
        self.assertEqual(self.control("G"),WAIT)
        if old_port:
            self.reject(self.frame(port=old_port))
            self.reject(self.frame(self.seq,self.ack,24,b"stale",port=old_port))
        received = self.dir / "从平板收到.bin"
        if not download:
            received.write_bytes(CHANGED)
        relay, guest = self.guest("receive" if download else "send", token, received)
        self.connect()
        # The actual Perl client's write shutdown becomes the virtual FIN.
        request = b"".join(iter(lambda: relay.recv(8192), b""))
        self.assertTrue(request.startswith(b"GET " if download else b"PUT "))
        self.push(request)
        self.eth.send(self.frame(self.seq, self.ack, 17))
        self.seq = (self.seq+1) & MASK
        for _ in range(300):
            sn, ack, flags, data = LINK["recv_tcp"](self.eth,self.addr)
            self.assertFalse(flags & 4, "reset before final reply")
            if data:
                self.assertEqual(self.ack,sn)
                relay.sendall(data)
                self.ack = (self.ack+len(data)) & MASK
            if flags & 1:
                self.assertEqual(ack,self.seq)
                self.ack = (self.ack+1) & MASK
                relay.shutdown(socket.SHUT_WR)
                break
            if data:
                self.eth.send(self.frame(self.seq,self.ack,16))
        else:
            self.fail("missing FIN")
        self.assertEqual(guest.wait(timeout=4), 0)
        self.assertEqual(guest.stderr.read(),b"")
        self.assertEqual(guest.stdout.read(),self.guest_log)
        self.assertNotIn(token, self.check_status(host, 0))
        # Cover both event orderings. A just-written receipt must stay routable
        # until its FIN is actually ACKed. A damaged ACK must not spend it.
        if download:
            self.assertEqual(self.control("D"),DRAIN)
            damaged = self.frame(self.seq,self.ack,16)
            damaged[50] ^= 1
            self.reject(damaged)
            self.assertEqual(self.control("S"),DRAIN)
        self.eth.send(self.frame(self.seq,self.ack,16))
        if not download:
            # Same socket FIFO provides a barrier after the final ACK.
            self.reject(self.frame(port=self.port+1))
            self.assertEqual(self.control("D"),CONFIRMED)
        self.await_state(CONFIRMED)
        self.reject(self.frame(self.seq,self.ack,24,b"late"))
        saved = received.read_bytes() if download else self.dst.read_bytes()
        self.assertEqual(saved, DATA if download else CHANGED)
        self.assertEqual(self.src.read_bytes(), DATA)
        print("FIN + ACK verified", "GET" if download else "PUT",
              len(saved), hashlib.sha256(saved).hexdigest())


class Flow(FlowPeer):
    def test_both_directions_same_epoch(self):
        self.reject(self.frame())
        self.transfer(True)
        old=self.port
        self.port+=1
        self.transfer(False, old_port=old)

    def test_cancel_before_fin_then_regrant(self):
        p, token=self.start("receive",fd=True,arm=self.arm)
        self.assertEqual(self.control("G"),WAIT)
        self.connect()
        self.push(self.put(token,CHANGED)+CHANGED[:1024])
        for _ in range(100):
            if list(self.inbox.glob(".yudi-in-*")):
                break
            time.sleep(.005)
        self.assertTrue(list(self.inbox.glob(".yudi-in-*")))
        self.assertEqual(self.control("X"),REVOKED)
        p.stdin.close()
        self.check_status(p,1)
        self.assertFalse(self.dst.exists())
        self.reject(self.frame(self.seq,self.ack,17))
        old=self.port
        self.port+=1
        self.transfer(False,old_port=old)

    def test_expired_before_syn(self):
        p,_ = self.start("send",fd=True,arm=self.arm)
        self.assertEqual(self.control("G",150),WAIT)
        self.await_state(REVOKED)
        self.reject(self.frame())
        p.stdin.close()
        self.check_status(p,1)

    def test_owner_gone_does_not_stop_local_dhcp(self):
        p,_ = self.start("send",fd=True,arm=self.arm)
        self.assertEqual(self.control("G"),WAIT)
        self.connect()
        # The TCP SYN does not mean slirp has attached its Unix endpoint.
        # Wait for the helper to accept before simulating a mid-stream exit.
        for _ in range(100):
            if not self.link.exists():
                break
            time.sleep(.005)
        self.assertFalse(self.link.exists())
        self.ctl.close()
        p.stdin.close()
        self.check_status(p,1)
        self.reject(self.frame(self.seq,self.ack,24,b"discard"))
        self.eth.send(LINK["DISCOVER"]())
        self.assertEqual(self.eth.recv(2048)[58:62],FROM)

    def test_owner_gone_before_handshake_ack(self):
        p,_ = self.start("send",fd=True,arm=self.arm)
        self.assertEqual(self.control("G"),WAIT)
        self.eth.send(self.frame())
        sn,ack,flags,_ = LINK["recv_tcp"](self.eth,self.addr)
        self.assertEqual((ack,flags & 18), (2,18))
        self.ctl.close()
        p.stdin.close()
        self.check_status(p,1)
        self.reject(self.frame(2,sn+1,16))

    def test_helper_exits_between_syn_and_ack(self):
        p,_ = self.start("send",fd=True,arm=self.arm)
        self.assertEqual(self.control("G"),WAIT)
        self.eth.send(self.frame())
        sn,ack,flags,_ = LINK["recv_tcp"](self.eth,self.addr)
        self.assertEqual((ack,flags & 18),(2,18))
        self.assertEqual(self.control("S"),WAIT)
        p.stdin.close()
        self.check_status(p,1)
        self.reject(self.frame(2,sn+1,16))
        self.assertEqual(self.control("S"),FAILED)
        self.reject(self.frame(2,sn+1,24,b"discard"))
        print("withdrawn helper: handshake ACK withheld, no premature FIN")

    def test_unexpected_get_body(self):
        p, token = self.start("send",fd=True,arm=self.arm)
        self.assertEqual(self.control("G"), WAIT)
        self.connect()
        self.push(b"GET"+ONCE["HEADER"]+token+
                  b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\nextra")
        self.check_status(p,1)
        self.assertEqual(self.control("X"), REVOKED)
        self.assertEqual(self.src.read_bytes(),DATA)


if __name__ == "__main__":
    unittest.main()
