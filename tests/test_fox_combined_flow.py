#!/usr/bin/env python3
"""Shared xnu-net: file upload across uplink loss, recovery, owner exit and stale packets."""
import hashlib
import os
from pathlib import Path
import runpy
import socket
import struct
import unittest

ROOT=Path(__file__).resolve().parents[1]
PICK=runpy.run_path(str(ROOT/'tests/test_fox_file_pick.py'))
A=PICK['Pick']
MENU,FLOW,LINK=(PICK[k] for k in ('MENU','FLOW','LINK'))
STAGED=os.getenv('YUDI_FILE9_BUILD')
KIT=os.getenv('YUDI_FILE9_KIT')
WORK=os.getenv('YUDI_PICK_BUILD')
NORMAL=bytes([192,168,77,5])


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@unittest.skipUnless(WORK and STAGED and KIT and os.getenv('YUDI_RADIO_LIBS') and os.getenv('QEMU_AARCH64'),
                     'requires private output, staged network, paired installer and ARM64 toolchain')
class CombinedFlow(unittest.TestCase):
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

    def setUp(self):
        PICK['Pick'].setUp(self)
        base,kit=(Path(p).resolve() for p in (STAGED,KIT))
        self.assertEqual(sha(kit/'xnu-net'),sha(base/'yudi-net-pick'))
        self.assertEqual(sha(kit/'yudi-file-picked'),sha(base/'user/yudi-file-picked'))
        receipt={Path(v).resolve():h for h,v in (line.split('  ',1)
                 for line in (base/'inputs.sha256').read_text().splitlines())}
        files=ROOT/'tools/boot-menu/files'
        for f in (base/'sources/xnu_net.c',base/'sources/rec-files-route.h',
                  base/'yudi-net-pick',base/'user/yudi-file-picked',base/'picker',
                  files/'owner.h',files/'flow.h',files/'pick-net.h',
                  Path(os.environ['YUDI_RADIO_LIBS']).resolve()/'libslirp.so.0'):
            self.assertEqual(sha(f),receipt[f],f.name)
        self.folder=self.dir/'fixture'
        user=self.folder/'user'
        user.mkdir(parents=True)
        (self.folder/'flow').symlink_to((Path(WORK)/'flow').resolve(strict=True))
        (self.folder/'picker').symlink_to(base/'picker')
        for name in ('ld-linux-aarch64.so.1','libc.so.6','libcrypto.so.3','yudi-file-picked'):
            (user/name).symlink_to((kit if name=='yudi-file-picked' else base/'user')/name)
        self.resolver=self.dir/'resolver'
        self.resolver.mkdir()
        self.ordinary=socket.socket(socket.AF_UNIX)
        self.addCleanup(self.ordinary.close)
        self.ordinary.bind(str(self.dir/'ordinary.sock'))
        self.ordinary.settimeout(3)
        self.ordinary.listen(1)
        self.seq2=7001
        self.ack2=0

    def regular(self,flags=16,data=b''):
        return LINK['packet'](b'RU'+NORMAL,self.seq2,self.ack2,flags,data,target=NORMAL,
                              source=self.addr,client=self.client)

    def expect(self,mark=None):
        for _ in range(120):
            packet=self.eth.recv(2048)
            if mark and packet==mark:
                return
            self.assertTrue(len(packet)>=54 and packet[23]==6 and packet[30:34]==self.addr,
                            'unexpected Ethernet or barrier record '+str(len(packet))+
                            (' drop' if packet==b'X' else ''))
            src=packet[26:30]
            seq,ack=struct.unpack('!II',packet[38:46])
            data=packet[34+4*(packet[46]>>4):14+int.from_bytes(packet[16:18],'big')]
            flags=packet[47]
            if not mark and src==NORMAL and (data or flags&7):
                return seq,ack,flags,data
            # In-flight ACKs for either flow are legitimate. No unexpected
            # SYN, FIN, reset or file data may be consumed by a lease barrier.
            self.assertIn(src,(NORMAL,FLOW['TO']))
            self.assertFalse(data or flags&7)
        self.fail('missing marker or ordinary data')

    def online(self,state):
        target=self.resolver/'resolv.conf'
        if state:
            t=self.dir/'new-lease'
            t.write_bytes(b'fixture-only\n')
            t.chmod(0o644)
            t.rename(target)
        else:
            target.unlink()
        self.expect(b'ON' if state else b'OFF')
        self.assertIsNone(self.net.poll())

    def connect_service(self):
        self.eth.send(self.regular(2))
        sn,ack,flags,data=self.expect()
        self.seq2+=1
        self.assertEqual((ack,flags&18,data),(self.seq2,18,b''))
        self.ack2=sn+1
        self.eth.send(self.regular())
        self.stream,_=self.ordinary.accept()
        self.stream.settimeout(3)
        self.addCleanup(self.stream.close)

    def echo(self,data,*,drop_ack=False):
        self.eth.send(self.regular(24,data))
        self.seq2+=len(data)
        self.assertEqual(self.stream.recv(len(data),socket.MSG_WAITALL),data)
        self.stream.sendall(data)
        sn,ack,flags,payload=self.expect()
        self.assertEqual((sn,ack,flags&7,payload),(self.ack2,self.seq2,0,data))
        self.ack2+=len(data)
        if drop_ack:
            # The inotify fd is serviced before the Ethernet fd in rec_serve.
            # Force one final pure ACK to arrive after the link change.
            self.online(False)
            self.eth.send(self.regular())
            self.expect(b'X')
        else:
            self.eth.send(self.regular())
            # A reply to a later frame on this same datagram queue fences the
            # final ACK. Never drain arbitrary X records across state changes.
            arp=b'\xff'*6+self.client+bytes.fromhex('0806 0001 0800 0604 0001')
            self.eth.send(arp+self.client+self.addr+bytes(6)+NORMAL+bytes(18))
            for _ in range(12):
                frame=self.eth.recv(2048)
                if len(frame)>=42 and frame[12:14]==b'\x08\x06':
                    self.assertEqual(frame[20:22],b'\x00\x02')
                    self.assertEqual(frame[28:32],NORMAL)
                    self.assertEqual(frame[32:42],self.client+self.addr)
                    break
                self.assertTrue(len(frame)>=54 and frame[23]==6 and frame[47]==16 and
                                frame[26:30] in (NORMAL,FLOW['TO']) and frame[30:34]==self.addr and
                                int.from_bytes(frame[16:18],'big')==20+4*(frame[46]>>4),
                                'unexpected non-ACK before ARP barrier')
            else:
                self.fail('missing ordered ARP reply')

    def test_shared_network_lifecycle(self):
        self.start(True)
        self.assertEqual(self.addr,self.second)
        self.online(True)
        self.connect_service()
        self.echo(b'ordinary-before-file')
        self.assertFalse((self.dir/'work/selected.sock').exists())
        # Same client, same source/destination ports, separate destination IP.
        path=self.dir/'synthetic'
        path.write_bytes(FLOW['CHANGED'])
        relay,guest=self.guest('send',b'0123456789abcdef',path)
        self.handshake()
        request=b''.join(iter(lambda:relay.recv(8192),b''))
        self.assertGreater(len(request),60000)
        self.push(request[:16384])
        self.echo(b'ordinary-during-file',drop_ack=True)
        self.eth.send(self.regular(24,b'held-offline'))
        self.expect(b'X')
        self.stream.settimeout(0.05)
        with self.assertRaises(socket.timeout):
            self.stream.recv(1)
        self.stream.settimeout(3)
        self.push(request[16384:49152])
        # A different valid lease cannot claim the active file, even when
        # Internet is unavailable or has just come back.
        for online in (False,True):
            if online:
                self.online(True)
            self.eth.send(self.frame(self.seq,self.ack,24,b'other',addr=self.first,client=MENU['EN']))
            self.expect(b'X')
            self.assertIsNone(self.picker.poll())
        self.echo(b'held-offline')
        self.push(request[49152:])
        self.eth.send(self.frame(self.seq,self.ack,17))
        self.seq+=1
        for _ in range(300):
            sn,ack,flags,data=LINK['recv_tcp'](self.eth,self.addr)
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
            self.fail('missing file FIN')
        self.assertEqual(guest.wait(timeout=4),0)
        self.assertIsNone(self.picker.poll())
        self.eth.send(self.frame(self.seq,self.ack,16))
        self.assertEqual(self.picker.wait(timeout=4),0)
        self.assertEqual(self.picker.stdout.read(),b'')
        self.assertFalse((self.dir/'owner').exists())
        self.assertFalse((self.dir/'work').exists())
        result=list((self.dir/'inbox').iterdir())
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].read_bytes(),FLOW['CHANGED'])
        self.echo(b'ordinary-after-owner-exit')
        self.online(False)
        self.online(True)
        self.eth.send(self.frame(port=self.port+1))
        self.expect(b'X')
        self.eth.send(self.frame(self.seq,self.ack,24,b'late'))
        self.expect(b'X')
        self.echo(b'ordinary-restored-no-file')
        print('upload_bytes=%d cycles=2 delayed_ack_drops=1 ordinary_roundtrips=5 switched_guests_denied=2 replay_denied=2'%
              len(FLOW['CHANGED']))


del A  # Keep unittest discovery limited to the new integration.


if __name__=='__main__':
    unittest.main()
