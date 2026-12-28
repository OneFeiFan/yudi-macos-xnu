#!/usr/bin/env python3
"""FILE-8. Simulated local swipe, real ARM64 authority and libslirp loop."""
import os
from pathlib import Path
import runpy
import socket
import subprocess
import tempfile
import unittest

HARNESS=runpy.run_path(str(Path(__file__).with_name("test_fox_file_authorize.py")))
MENU,FLOW,LINK=(HARNESS[k] for k in ("MENU","FLOW","LINK"))
B=os.getenv("YUDI_PICK_BUILD")


@unittest.skipUnless(B and os.getenv("QEMU_AARCH64") and os.getenv("YUDI_RADIO_LIBS"),
                     "set FILE-8 build and ARM64 runtime")
class Pick(unittest.TestCase):
    wifi=True
    configure=MENU["Menu"].configure
    lease=MENU["Menu"].lease
    guest=MENU["Menu"].guest
    address=FLOW["FlowPeer"].address
    frame=FLOW["FlowPeer"].frame
    reject=FLOW["FlowPeer"].reject
    push=FLOW["FlowPeer"].push
    handshake=HARNESS["Authorization"].handshake

    def setUp(self):
        scratch=tempfile.TemporaryDirectory(dir=B)
        self.addCleanup(scratch.cleanup)
        self.dir=Path(scratch.name)
        (self.dir/"Download").mkdir(mode=0o700)
        self.src=self.dir/"Download/draft"
        self.src.write_bytes(FLOW["DATA"])
        self.folder=Path(B).resolve()

    def test_back_timeout_and_symlink(self):
        (self.dir/"Download/alias").symlink_to("draft")
        subprocess.run([self.folder/"picker","cancel"],cwd=self.dir,check=True,timeout=5)
        self.assertFalse((self.dir/"owner").exists())
        self.assertFalse((self.dir/"inbox").exists())

    def start(self, receiving, *, unsafe=False):
        self.picker=subprocess.Popen([self.folder/"picker","receive" if receiving else "send"],
            stdout=subprocess.PIPE,cwd=self.dir,
            env=dict(os.environ,YUDI_PICK_USER=str(self.folder/"user")))
        def cleanup():
            if self.picker.poll() is None:
                self.picker.terminate()
                self.picker.wait(timeout=5)
            self.picker.stdout.close()
        self.addCleanup(cleanup)
        self.assertEqual(self.picker.stdout.readline(),b"ready\n")
        if unsafe:
            (self.dir/"work").chmod(0o755)
        self.eth,tx=socket.socketpair(socket.AF_UNIX,socket.SOCK_DGRAM)
        self.eth.settimeout(6)
        with tx:
            self.net=subprocess.Popen(FLOW["runner"](self.folder/"flow"),stdin=tx,cwd=self.dir)
        def stop():
            self.net.terminate()
            self.net.wait(timeout=4)
            self.eth.close()
        self.addCleanup(stop)
        self.port=49000
        if unsafe:
            # An unavailable file service must not answer ARP. Probe its known
            # address directly after checking both DHCP handshakes.
            self.first=self.lease(MENU["EN"],16)
            self.second=self.lease(MENU["WLAN"],17)
            self.client,self.addr,self.mac=MENU["EN"],self.first,b"RU"+FLOW["TO"]
            return
        self.configure()
        if receiving:
            self.address(MENU["WLAN"],self.second)
        self.reject(self.frame(addr=FLOW["FROM"]))
        self.assertFalse((self.dir/"work/selected.sock").exists())
        self.assertIsNone(self.picker.poll())

    def test_owner_refused_keep_network(self):
        self.start(False,unsafe=True)
        self.assertEqual(self.picker.wait(timeout=3),4)
        self.reject(self.frame())
        self.assertFalse((self.dir/"owner").exists())
        self.assertEqual(self.src.read_bytes(),FLOW["DATA"])
        self.assertEqual(self.lease(MENU["WLAN"],17),self.second)
        self.assertIsNone(self.net.poll())

    def test_exit_before_selection(self):
        self.start(False)
        self.net.terminate()
        self.assertEqual(self.net.wait(timeout=3),0)
        self.assertEqual(self.picker.wait(timeout=3),4)
        self.assertFalse((self.dir/"owner").exists())
        self.assertEqual(self.src.read_bytes(),FLOW["DATA"])

    def test_changed_while_booting(self):
        self.start(False)
        self.src.write_bytes(FLOW["CHANGED"])
        self.eth.send(self.frame())
        self.assertEqual(self.picker.wait(timeout=3),4)
        self.assertEqual(self.picker.stdout.read(),b"")
        self.assertFalse((self.dir/"owner").exists())
        self.assertFalse((self.dir/"work").exists())
        self.assertEqual(self.src.read_bytes(),FLOW["CHANGED"])

    def test_import(self):
        self.exchange(False)

    def test_export(self):
        self.exchange(True)

    def exchange(self,receive):
        self.start(receive)
        guest_file=self.dir/"访客新文档"
        if receive:
            guest_file.write_bytes(FLOW["CHANGED"])
        # Deterministic fake picker fixture. No reading live UI or credentials.
        relay,guest=self.guest("send" if receive else "receive",b"0123456789abcdef",guest_file)
        self.handshake()
        request=b"".join(iter(lambda:relay.recv(8192),b""))
        self.push(request)
        self.eth.send(self.frame(self.seq,self.ack,17))
        self.seq+=1
        for _ in range(300):
            sn,ack,flags,data=LINK["recv_tcp"](self.eth,self.addr)
            self.assertFalse(flags&4)
            if data:
                self.assertEqual(sn,self.ack)
                relay.sendall(data)
                self.ack+=len(data)
            if flags&1:
                self.assertEqual(ack,self.seq)
                self.ack+=1
                relay.shutdown(socket.SHUT_WR)
                break
            if data:
                self.eth.send(self.frame(self.seq,self.ack,16))
        else:
            self.fail("missing FIN")
        self.assertEqual(guest.wait(timeout=4),0)
        self.assertIsNone(self.picker.poll())
        self.eth.send(self.frame(self.seq,self.ack,16))
        self.assertEqual(self.picker.wait(timeout=4),0)
        self.assertEqual(self.picker.stdout.read(),b"")
        self.assertFalse((self.dir/"owner").exists())
        self.assertFalse((self.dir/"work").exists())
        self.assertEqual(self.src.read_bytes(),FLOW["DATA"])
        if receive:
            files=list((self.dir/"inbox").iterdir())
            self.assertEqual(len(files),1)
            self.assertEqual(files[0].read_bytes(),FLOW["CHANGED"])
        else:
            self.assertEqual(guest_file.read_bytes(),FLOW["DATA"])
        self.reject(self.frame(port=self.port+1))


if __name__=="__main__":
    unittest.main()
