#!/usr/bin/env python3
"""FILE-10. Real curl on a private Unix socket, real ARM64 slirp, synthetic Ethernet."""
import os
from pathlib import Path
import runpy
import shutil
import socket
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree as ET

HERE=Path(__file__).resolve().parent
FIRST=HERE.parent/"tools/boot-menu/files/first"
PICK=runpy.run_path(str(HERE/"test_fox_file_pick.py"))
UI=runpy.run_path(str(HERE/"test_fox_file_pick_ui.py"))
A=PICK['Pick']
LINK=PICK['LINK']
B=os.getenv("YUDI_PICK_BUILD")
MENU=os.getenv("YUDI_FIRST_MENU")
FLOW=os.getenv("YUDI_FIRST_FLOW")
ZIP="Yudi-Exchange.zip"


@unittest.skipUnless(MENU and B and FLOW and os.getenv("QEMU_AARCH64") and os.getenv("YUDI_RADIO_LIBS"),
                     "needs FILE-9 menu + flow and the optional FILE-10 build")
class First(unittest.TestCase):
    wifi=True
    configure=A.configure
    lease=A.lease
    address=A.address
    frame=A.frame
    reject=A.reject
    push=A.push
    handshake=A.handshake
    guest=A.guest
    start=A.start

    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory(dir=B)
        cls.addClassCleanup(tmp.cleanup)
        work=Path(tmp.name).resolve()
        cls.bin=work
        (work/'user').symlink_to((Path(B)/'user').resolve(strict=True))
        (work/'flow').symlink_to(Path(FLOW).resolve(strict=True))
        files=('gui.cpp','text.cpp','pick.hpp','theme/portrait_hdpi/pages/reboot.xml')
        for name in files:
            target=work/'gui'/name
            target.parent.mkdir(exist_ok=True,parents=True)
            shutil.copyfile(Path(MENU)/'gui'/name,target)
        patch=work/'first.patch'
        runpy.run_path(str(FIRST/'stage.py'))['menu'](Path(MENU),patch)
        subprocess.run(['git','apply','--no-index','--whitespace=error',patch],check=True,cwd=work,
                       env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(work.parent)))
        page=ET.parse(work/'gui'/files[-1])
        acts=page.findall(".//page[@name='reboot']//action[@function='yudiHost']")
        if [a.text for a in acts]!=['first','select','inbox']:
            raise AssertionError('Unexpected menu')
        menu=(work/'gui/gui.cpp').read_text()
        handlers=menu[menu.index("void yudi_discard_pick() {"):menu.index("int GUIAction::yudiStatus")]
        code=UI['PREAMBLE']+handlers+(HERE/'fox_files_first.cpp').read_text()
        subprocess.run(['nice','-n','15','c++','-std=c++17','-O2','-Wall','-Wextra','-Werror',
                        '-Igui','-x','c++','-','-o','picker'],cwd=work,check=True,text=True,
                        env=dict(os.environ,TMPDIR=str(work)),input=code)

    def setUp(self):
        A.setUp(self)
        self.folder=self.bin
        self.runtime=self.dir/'runtime'
        self.runtime.mkdir(mode=0o755)
        self.source=self.runtime/ZIP
        shutil.copyfile(self.folder/'user'/ZIP,self.source)
        self.source.chmod(0o644)
        self.output=self.dir/ZIP
        os.environ.pop("FIRST_MODE",None)
        self.addCleanup(os.environ.pop,"FIRST_MODE",None)

    def curl(self,wrong=False):
        # The fake credential is sent only over a pipe, never logged or
        # placed on argv. Never bind any IP port, even for the curl adapter.
        listener=socket.socket(socket.AF_UNIX)
        self.addCleanup(listener.close)
        listener.settimeout(4)
        path=str(self.dir/'c')
        listener.bind(path)
        listener.listen(1)
        client=subprocess.Popen(['curl','-q','--unix-socket',path,'--noproxy','*',
                                 '--max-time','6','-sfOJ','--config','-',
                                 'http://192.168.77.4:8080/get'],
                                cwd=self.dir,stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        def reap():
            if client.poll() is None:
                client.terminate()
                client.wait(timeout=4)
        self.addCleanup(reap)
        client.stdin.write(b'user = "yudi:'+ (b'f'*16 if wrong else b'0123456789abcdef') + b'"\n')
        client.stdin.close()
        conn,_=listener.accept()
        self.addCleanup(conn.close)
        conn.settimeout(4)
        data=b""
        while not data.endswith(b"\r\n\r\n"):
            chunk=conn.recv(1024)
            if not chunk or len(data)+len(chunk)>512:
                self.fail("unexpected curl headers")
            data+=chunk
        return client,conn,data

    def test_unavailable(self):
        def reject():
            subprocess.run([self.bin/'picker','blocked'],cwd=self.dir,check=True,timeout=3)
            self.assertFalse((self.dir/'owner').exists())
        self.source.chmod(0o666)
        reject()
        self.source.unlink()
        reject()
        self.source.symlink_to(self.src)
        reject()

    def denied(self,case):
        if case=='modified':
            data=self.source.read_bytes()
            self.source.write_bytes(data[:-1]+bytes([data[-1]^1]))
        if case=='ordinary':
            os.environ["FIRST_MODE"]="ordinary"
            self.src.write_bytes(self.source.read_bytes())
        self.start(False)
        client,conn,request=self.curl(case=='wrong')
        self.handshake()
        if case=='path':
            request=request.replace(b"GET /get ",b"GET /other ")
        if case=='extra':
            request=request.replace(b"\r\n\r\n",b"\r\nContent-Length: 3\r\n\r\nabc")
        self.push(request)
        self.assertNotEqual(self.picker.wait(timeout=3),0)
        conn.close()
        self.assertNotEqual(client.wait(timeout=3),0)
        self.assertFalse(self.output.exists())
        self.assertFalse((self.dir/'owner').exists())
        self.assertFalse((self.dir/'work').exists())

    def test_wrong_code(self): self.denied('wrong')
    def test_changed_zip(self): self.denied('modified')
    def test_other_path(self): self.denied('path')
    def test_body(self): self.denied('extra')
    def test_ordinary_mode_rejects_curl(self): self.denied('ordinary')

    def receive(self,exists=False):
        if exists:
            self.output.write_bytes(b'old')
        self.start(False)
        client,conn,request=self.curl()
        self.handshake()
        self.push(request)
        response=b''
        for _ in range(150):
            sn,ack,flags,data=LINK["recv_tcp"](self.eth,self.addr)
            self.assertFalse(flags&5)
            if not data: continue
            self.assertEqual(sn,self.ack)
            self.ack+=len(data)
            self.eth.send(self.frame(self.seq,self.ack,16))
            response+=data
            try:
                conn.sendall(data)
            except (BrokenPipeError,ConnectionResetError):
                if not exists: raise
            if exists and b"\r\n\r\n" in response:
                self.assertNotEqual(client.wait(timeout=3),0)
                self.assertEqual(self.output.read_bytes(),b'old')
                conn.close()
                self.eth.send(self.frame(self.seq,self.ack,20))
                self.assertNotEqual(self.picker.wait(timeout=4),0)
                return
            if response.partition(b"\r\n\r\n")[2]==self.source.read_bytes():
                break
        else:
            self.fail("missing file response")
        self.assertEqual(client.wait(timeout=3),0)
        self.assertEqual(conn.recv(1),b'')
        self.assertIsNone(self.picker.poll())
        self.eth.send(self.frame(self.seq,self.ack,17))
        self.seq+=1
        for _ in range(80):
            sn,ack,flags,data=LINK["recv_tcp"](self.eth,self.addr)
            self.assertFalse(flags&4 or data)
            if flags&1:
                self.assertEqual(ack,self.seq)
                self.ack+=1
                break
        else: self.fail("missing host FIN")
        self.assertIsNone(self.picker.poll())
        self.eth.send(self.frame(self.seq,self.ack,16))
        self.assertEqual(self.picker.wait(timeout=4),0)
        self.assertEqual(self.output.read_bytes(),self.source.read_bytes())
        self.assertFalse((self.dir/'owner').exists())
        self.assertFalse((self.dir/'work').exists())
        self.reject(self.frame(port=self.port+1))

    def test_first(self): self.receive()
    def test_existing(self): self.receive(True)
    def test_original(self):
        os.environ["FIRST_MODE"]="ordinary"
        A.exchange(self,False)


if __name__=='__main__':
    unittest.main()
