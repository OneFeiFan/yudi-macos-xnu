# SPDX-License-Identifier: MIT
"""Offline synthetic document transfer over the existing REC network library."""
from pathlib import Path
import hashlib
import os
import runpy
import socket
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
DISCOVER = runpy.run_path(str(ROOT/'tools/installer/network/check_dhcp.py'))['discover']
CLIENT = bytes.fromhex('020000000002')
FROM, TO = map(socket.inet_aton, ('192.168.77.2','192.168.77.4'))


def check(data):
    data += bytes(len(data)%2)
    value = sum(x[0] for x in struct.iter_unpack('!H',data))
    while value >> 16:
        value = (value & 65535)+(value >> 16)
    return value ^ 65535


def packet(mac, seq=1, ack=0, flags=2, data=b'', port=8080, target=TO, *, source=FROM, client=CLIENT):
    tcp = bytearray(struct.pack('!HHIIHHHH',49000,port,seq,ack,0x5000|flags,8192,0,0)+data)
    struct.pack_into('!H',tcp,16,check(source+target+struct.pack('!HH',6,len(tcp))+tcp))
    ip = bytearray(struct.pack('!BBHHHBBH',0x45,0,20+len(tcp),9,0x4000,64,6,0)+source+target)
    struct.pack_into('!H',ip,10,check(ip))
    return mac+client+b'\x08\x00'+ip+tcp


def recv_tcp(eth, target=FROM):
    for _ in range(160):
        p=eth.recv(2048)
        if len(p)>=54 and p[23]==6 and p[26:34]==TO+target:
            seq,ack=struct.unpack('!II',p[38:46])
            body=p[34+4*(p[46]>>4):14+int.from_bytes(p[16:18],'big')]
            return seq,ack,p[47],body
    raise AssertionError('missing TCP response')


@unittest.skipUnless(os.getenv('YUDI_FILES_FIXTURE'),'requires local libslirp fixture')
class FileLink(unittest.TestCase):
    def test_closed_then_bidirectional(self):
        with tempfile.TemporaryDirectory(dir='.') as d, socket.socket(socket.AF_UNIX) as server:
            addr=str(Path(d)/'selected.sock')
            server.bind(addr)
            server.settimeout(4)
            server.listen(1)
            parent,child=socket.socketpair(socket.AF_UNIX,socket.SOCK_DGRAM)
            parent.settimeout(4)
            with parent,child:
                args=[os.environ['YUDI_FILES_FIXTURE'],addr]
                if os.getenv('QEMU_AARCH64'):
                    lib=Path(os.environ['YUDI_RADIO_LIBS']).resolve()
                    # Downloaded artifacts drop executable bits. Work on a
                    # private copy just as the production staging step does.
                    loader=Path(d)/'loader'
                    shutil.copyfile(lib/'ld-linux-aarch64.so.1',loader)
                    loader.chmod(0o700)
                    args=[os.environ['QEMU_AARCH64'],loader,
                          '--library-path',lib,*args]
                proc=subprocess.Popen(args,stdin=child)
                child.close()
                try:
                    self.exchange(parent,server)
                    parent.send(b'q')
                    self.assertEqual(proc.wait(timeout=4),0)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()

    def exchange(self,eth,server):
        def expect(tx,rx):
            eth.send(tx)
            self.assertEqual(eth.recv(2048),rx)
        eth.send(DISCOVER())
        self.assertEqual(eth.recv(2048)[58:62],FROM)
        expect(packet(CLIENT),b'X')
        expect(b'+',b'+')
        eth.send(b'\xff'*6+CLIENT+bytes.fromhex('0806 0001 0800 0604 0001')+
                 CLIENT+FROM+bytes(6)+TO+bytes(18))
        arp=eth.recv(2048)
        self.assertEqual(arp[20:22],b'\x00\x02')
        self.assertEqual(arp[28:32],TO)
        mac=arp[22:28]
        expect(packet(mac,port=8081),b'X')
        expect(packet(mac,target=socket.inet_aton('192.0.2.10')),b'N')
        for index,byte in [(20,0x20),(46,0xf0),(16,0xff),(26,10)]:
            bad=bytearray(packet(mac))
            bad[index]=byte
            expect(bad,b'X')
        eth.send(packet(mac))
        sn,ack,flags,_=recv_tcp(eth)
        self.assertEqual((ack,flags&18),(2,18))
        ack_to_server=(sn+1)&0xffffffff
        eth.send(packet(mac,2,ack_to_server,16))
        incoming='文件甲 · 断网编辑'.encode()+b'\0'+bytes(range(256))*256
        outgoing='文件乙 · 保存副本'.encode()+b'\0'+incoming
        with server.accept()[0] as local:
            local.settimeout(4)
            for offset in range(0,len(outgoing),1024):
                chunk=outgoing[offset:offset+1024]
                eth.send(packet(mac,2+offset,ack_to_server,24,chunk))
                self.assertEqual(local.recv(len(chunk),socket.MSG_WAITALL),chunk)
            local.sendall(incoming)
            body=b''
            while len(body)<len(incoming):
                s,a,flags,part=recv_tcp(eth)
                if not part:
                    continue
                self.assertEqual((s,a),((ack_to_server+len(body))&0xffffffff,2+len(outgoing)))
                body+=part
                eth.send(packet(mac,a,(s+len(part))&0xffffffff,16))
            self.assertEqual(body,incoming)
            expect(b'-',b'-')
            expect(packet(mac),b'X')
            expect(packet(mac,2+len(outgoing),(ack_to_server+len(body))&0xffffffff,24,b'late'),b'X')
            local.sendall(b'late reply on an already open stream')
            self.assertEqual(eth.recv(2048),b'D')
            local.setblocking(False)
            with self.assertRaises(BlockingIOError):
                local.recv(1)
        print('private UNIX + guest TCP, no NIC, bytes',len(incoming),len(outgoing),
              'SHA256',hashlib.sha256(incoming+outgoing).hexdigest())


if __name__=='__main__':
    unittest.main()
