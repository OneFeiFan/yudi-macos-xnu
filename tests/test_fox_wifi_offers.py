#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""No wlan0 or privileged operation. All datagrams use a synthetic socket pair."""
import os
from pathlib import Path
import socket
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT=Path(__file__).resolve().parents[1]


def row(index,signal=-55,*,name=b'A',mac=None,update=7,flags='[ESS]',age=1,
        cap=0x401,beacon=100,extra=b'',ie=None):
    if mac is None:
        mac='02:00:00:00:00:%02x'%index
    if ie is None:
        ie=(bytes([0,len(name)])+name+extra).hex()
    ident=f'id={index}\nbssid={mac}\n'
    epoch=f'update_idx={update}\n'
    details=f'freq=2412\nbeacon_int={beacon}\ncapabilities=0x{cap:04x}\nlevel={signal}\nie={ie}\n'
    return (index,(ident+details+epoch).encode(),(ident+f'age={age}\nflags={flags}\n'+epoch).encode())


def pages(rows,which):
    if not rows:
        yield 0,b''
    first=0
    for base in range(0,len(rows),12):
        batch=rows[base:base+12]
        end=b'####\n' if base+len(batch)==len(rows) else b'====\n'
        yield first,b'====\n'.join(item[which] for item in batch)+end
        first=batch[-1][0]+1


class Offers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        out=ROOT/'out/rec-wifi-offers'
        out.mkdir(mode=0o700,parents=True,exist_ok=True)
        cls.stage=TemporaryDirectory(dir=out)
        cls.addClassCleanup(cls.stage.cleanup)
        cls.exe=Path(cls.stage.name)/'offers-test'
        sp.run(['cc','-std=gnu11','-Wall','-Wextra','-Werror','-g','-O1','-no-pie',
                '-fsanitize=address,undefined','-fno-sanitize-recover=all',
                '-Wl,--wrap=connect,--wrap=bind,--wrap=lstat,--wrap=geteuid',
                'tools/boot-menu/wifi/approve/scan/offers.c','tests/fox_wifi_offers.c',
                '-o',cls.exe],cwd=ROOT,check=True)

    def run_scan(self,rows,*,fail='',baseline=6):
        user,peer=socket.socketpair(socket.AF_UNIX,socket.SOCK_DGRAM)
        with user,peer:
            user.settimeout(3)
            env=dict(os.environ,TEST_DGRAM=str(peer.fileno()),ASAN_OPTIONS='detect_leaks=1:halt_on_error=1')
            with sp.Popen([self.exe],env=env,pass_fds=(peer.fileno(),),stdin=sp.DEVNULL,
                          stdout=sp.PIPE,stderr=sp.PIPE) as p:
                try:
                    def expect(command):
                        self.assertTrue(user.recv(2048)==command.encode(),'unexpected CTRL transaction')
                    expect('ATTACH')
                    user.send(b'OK\n')
                    expect('BSS RANGE=0- MASK=420001')
                    user.send(f'id=0\nupdate_idx={baseline}\n####\n'.encode() if baseline else b'')
                    expect('SCAN')
                    if fail=='busy':
                        user.send(b'FAIL-BUSY\n')
                    else:
                        user.send(b'OK\n')
                        user.send(b'<3>CTRL-EVENT-SCAN-STARTED ')
                        user.send(b'<3>CTRL-EVENT-SCAN-RESULTS ')
                        for start,data in pages(rows,1):
                            expect(f'BSS RANGE={start}- MASK=42049f')
                            user.send(data)
                        if fail!='overflow':
                            for start,data in pages(rows,2):
                                expect(f'BSS RANGE={start}- MASK=420a03')
                                if fail=='truncated':
                                    user.send(data[:-5])
                                    break
                                if fail=='changed':
                                    user.send(b'<3>CTRL-EVENT-SCAN-STARTED ')
                                    break
                                user.send(data)
                    expect('DETACH')
                    output,errors=p.communicate(timeout=3)
                    self.assertEqual(len(errors),0)
                    self.assertEqual(p.returncode,4 if fail else 0)
                    self.assertTrue(not fail or not output)
                    return output
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.communicate()

    def test_order_filter_and_binary(self):
        rows=[row(1,-55,name=b'\0\n\xff'),row(2,-32,name=b'B'),row(3,-32,name=b'B'),
              row(4,flags='[WPA2][ESS]'),row(5,cap=0x411),row(6,cap=2),
              row(7,name=b''),row(8,name=b'\0\0'),row(9,flags='[WPS][ESS]'),
              row(10,age=11),row(11,update=6),row(12,extra=b'\x30\0'),
              row(13,extra=b'\xdd\4\0\x50\xf2\1'),row(14,extra=b'\xdd\4\x50\x6f\x9a\x1c'),
              row(15),row(16,mac='02:00:00:00:00:0f'),row(17,ie='000241'),
              row(18,signal=0),row(19,beacon=0),row(20,mac='01:00:00:00:00:01'),
              row(21,extra=b'\xdd\4\0\x50\xf2\4')]
        expected=b'020000000002 42\n020000000003 42\n020000000001 000aff\n'
        self.assertTrue(self.run_scan(rows)==expected)

    def test_no_fresh_entries(self):
        self.assertFalse(self.run_scan([row(1,update=6)]))
        self.assertFalse(self.run_scan([],baseline=0))

    def test_capacity(self):
        rows=[row(i,name=bytes(range(32))) for i in range(128)]
        result=self.run_scan(rows,baseline=0)
        self.assertEqual(len(result),128*78)
        self.assertTrue(result==b''.join(f'0200000000{i:02x} {bytes(range(32)).hex()}\n'.encode()
                                         for i in range(128)))
        self.run_scan(rows+[row(128)],fail='overflow')

    def test_abort_without_partial_output(self):
        for fault in ('busy','truncated','changed'):
            self.run_scan([row(1)],fail=fault)

    def test_private_pipe_and_state_required(self):
        p=sp.run([self.exe],stdout=sp.DEVNULL,stderr=sp.PIPE,check=False)
        self.assertEqual(p.returncode,2)
        p=sp.run([self.exe],env=dict(os.environ,TEST_UNSAFE='1'),capture_output=True,check=False)
        self.assertTrue(p.returncode==2 and not p.stdout and not p.stderr)


if __name__=='__main__':
    unittest.main()
