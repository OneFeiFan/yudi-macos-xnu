#!/usr/bin/env python3
"""FILE-7. One-shot ARM64 authority + live slirp loop + guest menu replay."""
import os
from pathlib import Path
import runpy
import select
import socket
import subprocess
import sys
import time
import unittest

MENU=runpy.run_path(str(Path(__file__).with_name("test_fox_file_menu.py")))
FLOW,ONCE,LINK=(MENU[x] for x in ("FLOW","ONCE","LINK"))
ARM=os.getenv("YUDI_AUTHORIZE_ARM64")
# Pre-open all handles outside the child, move them to the owner ABI without
# descriptor collisions. No path or grant is passed in the command line.
INHERIT="""
import fcntl,os,sys
handles=[fcntl.fcntl(int(x),fcntl.F_DUPFD_CLOEXEC,10) for x in sys.argv[1:5]]
for i,fd in enumerate(handles,3): os.dup2(fd,i)
os.execv(sys.argv[5],sys.argv[5:])
"""


@unittest.skipUnless(ARM and os.getenv("YUDI_FILES_WIFI")=="1", "needs FILE-6 WIFI + FILE-7 authority")
class Authorization(FLOW["FlowPeer"]):
    wifi=True
    lease=MENU["Menu"].lease
    configure=MENU["Menu"].configure
    guest=MENU["Menu"].guest

    def open_owner(self, direction, *, ttl=12, approve=True, expecting=True):
        read,write=os.pipe()
        selected=os.open(self.src if direction=="send" else self.inbox,os.O_RDONLY)
        private=os.open(self.dir,os.O_RDONLY|os.O_DIRECTORY)
        fds=(selected,write,self.ctl.fileno(),private)
        args=[sys.executable,"-I","-S","-c",INHERIT,*map(str,fds),
              *FLOW["runner"](ARM),direction,str(ttl),str(self.generation+1)]
        try:
            p=subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                               pass_fds=fds,cwd=FLOW["OUT"])
        finally:
            for fd in (private,write,selected):
                os.close(fd)
        def release():
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
            for stream in (p.stdin,p.stdout,p.stderr):
                stream.close()
        self.addCleanup(release)
        instruction="ALLOW" if direction=="send" else "ALLOW "+self.dst.name
        try:
            p.stdin.write(((instruction if approve else "CANCEL")+"\n").encode())
            p.stdin.flush()
            self.assertTrue(select.select([read],[],[],6)[0],"UI code handoff stalled")
            token=os.read(read,128).strip()
        finally:
            os.close(read)
        if expecting:
            self.assertEqual(len(token),16)
            self.generation+=1
        else:
            self.assertEqual(token,b"")
        return p,token

    def handshake(self):
        self.seq=10
        self.eth.send(self.frame(seq=self.seq))
        sn,ack,flags,_=LINK["recv_tcp"](self.eth,self.addr)
        self.seq+=1
        self.assertEqual((ack,flags&18),(self.seq,18))
        self.ack=sn+1
        self.eth.send(self.frame(self.seq,self.ack,16))

    def single(self, receive, *, drop_ack=False):
        host,token=self.open_owner("receive" if receive else "send")
        path=self.dir/"访客保存的文档.bin"
        if receive:
            path.write_bytes(FLOW["CHANGED"])
        relay,guest=self.guest("send" if receive else "receive",token,path)
        self.handshake()
        request=b"".join(iter(lambda:relay.recv(8192),b""))
        self.push(request)
        self.eth.send(self.frame(self.seq,self.ack,17))
        self.seq+=1
        for _ in range(300):
            sn,ack,flags,data=LINK["recv_tcp"](self.eth,self.addr)
            self.assertFalse(flags&4)
            if data:
                self.assertEqual(self.ack,sn)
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
            self.fail("no terminal FIN")
        self.assertEqual(guest.wait(timeout=4),0)
        self.assertEqual(guest.stderr.read()+guest.stdout.read(),b"")
        # No Python G, D or X here. The real controller must wait on FIN ACK.
        self.assertIsNone(host.poll())
        self.assertEqual((self.dst if receive else path).read_bytes(),
                         FLOW["CHANGED"] if receive else FLOW["DATA"])
        if drop_ack:
            host.stdin.close()
            self.assertEqual(self.check_status(host,3),b"FILE7 uncertain\n")
            self.assertEqual(self.control("S"),FLOW["REVOKED"])
            self.assertEqual(self.dst.read_bytes(),FLOW["CHANGED"])
        else:
            self.eth.send(self.frame(self.seq,self.ack,16))
            self.assertEqual(self.check_status(host,0),b"FILE7 confirmed\n")
            self.assertEqual(self.control("S"),FLOW["CONFIRMED"])
        self.reject(self.frame(self.seq,self.ack,24,b"late"))
        self.assertEqual(self.src.read_bytes(),FLOW["DATA"])

    def test_one_shot_handoff_import_and_export(self):
        self.single(False)
        self.port+=1
        self.address(MENU["WLAN"],self.second)
        self.single(True)

    def test_published_before_ack_lost(self):
        self.single(True,drop_ack=True)
        p,_=self.open_owner("receive",expecting=False)
        self.assertEqual(self.check_status(p,1),b"FILE7 unused\n")
        self.assertEqual(self.dst.read_bytes(),FLOW["CHANGED"])

    def test_menu_cancel_partial_and_regrant(self):
        p,token=self.open_owner("receive")
        self.handshake()
        self.push(self.put(token,FLOW["CHANGED"])+FLOW["CHANGED"][:1024])
        for _ in range(100):
            if list(self.inbox.glob(".yudi-in-*")):
                break
            time.sleep(.005)
        self.assertTrue(list(self.inbox.glob(".yudi-in-*")))
        p.stdin.write(b"CANCEL\n")
        p.stdin.flush()
        self.assertEqual(self.check_status(p,1),b"FILE7 revoked\n")
        self.assertFalse(self.dst.exists())
        self.assertEqual(self.control("S"),FLOW["REVOKED"])
        self.reject(self.frame(self.seq,self.ack,17))
        self.port+=1
        self.single(True)

    def test_decline_busy_and_owner_exit(self):
        rejected,_=self.open_owner("send",approve=False,expecting=False)
        self.assertEqual(self.check_status(rejected,1),b"FILE7 unused\n")
        self.assertEqual(self.control("S"),FLOW["IDLE"])
        p,_=self.open_owner("send")
        second,_=self.open_owner("receive",expecting=False)
        self.assertEqual(second.wait(timeout=4),2)
        self.assertTrue(self.link.exists())
        p.stdin.close()
        self.assertEqual(self.check_status(p,1),b"FILE7 revoked\n")
        self.assertEqual(self.control("S"),FLOW["REVOKED"])
        self.reject(self.frame())

    def test_signal_and_expiry(self):
        p,_=self.open_owner("send")
        p.terminate()
        self.assertEqual(self.check_status(p,1),b"FILE7 revoked\n")
        self.assertEqual(self.control("S"),FLOW["REVOKED"])
        pending,_=self.open_owner("send",ttl=1)
        self.assertEqual(self.check_status(pending,1),b"FILE7 revoked\n")
        self.assertEqual(self.control("S"),FLOW["REVOKED"])
        self.reject(self.frame())

    def test_lost_control_disables_files(self):
        p,_=self.open_owner("send")
        self.ctl.shutdown(socket.SHUT_RDWR)
        self.assertEqual(self.check_status(p,5),b"FILE7 lost\n")
        self.reject(self.frame())
        self.assertEqual(self.lease(MENU["EN"],16),self.first)


if __name__=="__main__":
    unittest.main()
