#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Isolated guest save over the actual AArch64 file loop. Never use a NIC."""
import os
from pathlib import Path
import runpy
import socket
import subprocess
import tempfile
import unittest
import zipfile
from unittest.mock import patch

T=Path(__file__).resolve().parent
P=runpy.run_path(str(T/'test_fox_file_pick.py'))
M=P['MENU']
H=P['Pick']
LINK=P['LINK']
TOP=T.parent/'out/rec-space-next'
TARGET=os.getenv('YUDI_PICK_BUILD')
FIXTURE=r'''
#include <sys/statvfs.h>
#include <string.h>
#include <stdlib.h>
int __wrap_fstatvfs(int fd,struct statvfs *s) {
    const char *p=getenv("SPACE_TEST");
    if (!p || fd<=0 || !strcmp(p,"io")) return -1;
    memset(s,0,sizeof *s);
    s->f_frsize=4096;
    s->f_bavail=strtoul(p,NULL,10);
    s->f_blocks=s->f_bfree=500000;
    if (!strcmp(p,"bad")) s->f_frsize=0;
    return 0;
}
'''


@unittest.skipUnless(TARGET and os.getenv('YUDI_RADIO_LIBS') and os.getenv('QEMU_AARCH64'),'configure isolated build')
class Session(unittest.TestCase):
    wifi=True
    setUp,start,configure,lease,guest=H.setUp,H.start,H.configure,H.lease,H.guest
    frame,reject,address,push,handshake=H.frame,H.reject,H.address,H.push,H.handshake

    @classmethod
    def setUpClass(cls):
        cls.build=b=Path(TARGET).resolve()
        assert b.is_relative_to(TOP) and b.is_dir()
        tmp=tempfile.TemporaryDirectory(dir=TOP)
        cls.addClassCleanup(tmp.cleanup)
        cls.stub=c=Path(tmp.name)
        cls.unpacked=c/'Yudi-Space'
        cls.unpacked.mkdir()
        names=('LICENSE','choose.pl','Space-Exchange.command')
        with zipfile.ZipFile(b/'Yudi-Space.zip') as z:
            assert sorted(z.namelist())==sorted('Yudi-Space/'+n for n in names)
            for name in names:
                data=z.read('Yudi-Space/'+name)
                assert data==(b/'Yudi-Space'/name).read_bytes()
                (cls.unpacked/name).write_bytes(data)
        s=Path(os.environ['YUDI_RADIO_LIBS']).resolve().parent
        f=T.parent/'tools/boot-menu/files'
        (c/'user').mkdir()
        for file in ('picker','flow','sources'):
            (c/file).symlink_to(b/file)
        for n in ('ld-linux-aarch64.so.1','libc.so.6','libcrypto.so.3'):
            (c/'user'/n).symlink_to(b/'user'/n)
        (c/'synthetic.c').write_text(FIXTURE)
        subprocess.run(['aarch64-linux-gnu-gcc','-std=gnu11','-O2','-Wall','-Werror',
                        '-I'+str(b/'sources'),'-I'+str(f),'-I'+str(s/'sys/usr/include/aarch64-linux-gnu'),
                        '-I'+str(s/'sys/usr/include'),'-L'+str(s/'link'),'-Wl,-rpath-link,'+str(s/'run'),
                        b/'sources/authorize.c',c/'synthetic.c','-Wl,--wrap=fstatvfs',
                        s/'run/libcrypto.so.3','-o',c/'user/yudi-file-picked'],check=True)
        cls.tmp=tmp

    def boot(self, *, low=False):
        directory=self.dir/'release'
        (directory/'guest').mkdir(parents=True)
        (directory/'guest/yudi-payload.img').write_bytes(b'abc')
        disk=self.dir/'synthetic.img'
        disk.write_bytes(b'disk')
        batt=self.dir/'battery'
        batt.mkdir()
        (batt/'capacity').write_text('4' if low else '87')
        (batt/'status').write_text('Discharging')
        sh=(self.build/'yudi-storage.sh').read_text().replace('/sys/class/power_supply/battery',str(batt))
        (self.dir/'yudi-storage.sh').write_text(sh)
        script=(self.build/'yudi-recovery.sh').read_text()
        before=script[script.index('space_rc=0'):script.index('if [ "$action" = check ]; then echo YUDI_RECOVERY_CHECKED')]
        invoke=next(r for r in script.splitlines() if r.startswith('YUDI_REC_VOLUME=$YUDI_REC_VOLUME sh'))
        (directory/'start.sh').write_text('printf "local %s\\n" "$YUDI_REC_VOLUME"\n')
        fixture='set -eu\nbin=$1; release=$2; disk=$3; tag=test\nerror(){ exit "$2"; }\n'+before+invoke+'\n'
        r=subprocess.run(['sh','-s','--',self.dir,directory,disk],text=True,input=fixture,capture_output=True)
        self.assertNotIn('YUDI_VOLUME=',r.stdout)
        self.assertNotIn(str(self.dir),r.stdout+r.stderr)
        self.assertEqual(r.returncode,73 if low else 0,r.stderr)
        if low:
            self.assertNotIn('local ',r.stdout)
            return
        marker,device=r.stdout.splitlines()[-1].split()
        self.assertEqual((marker,int(device)),('local',disk.stat().st_dev))
        return device

    def case(self,blocks=None,level=1,*,different=False,missing=False,legacy=False,cancel=False):
        dev=self.boot()
        if different:
            dev=str(int(dev)+1)
        if blocks is not None:
            self.folder=self.stub
        with patch.dict(os.environ,YUDI_REC_VOLUME=dev,SPACE_TEST=str(blocks)):
            if missing:
                os.environ.pop('YUDI_REC_VOLUME')
            self.start(False)
        dst=self.dir/'received'
        code=M['PICK'].replace('*YudiFiles::dialog = sub {','''*YudiFiles::dialog = sub {
    if ($_[0] =~ /macOS/) {
        print STDERR ($_[0] =~ /256 MiB/ ? "critical\\n" : $_[0] =~ /1 GiB/ ? "low\\n" : "unknown\\n");
        return "'''+('stop' if cancel else 'proceed')+'''\\n";
    }''')
        module=M['ONCE']['FILES'] if legacy else self.unpacked
        with patch.dict(H.guest.__globals__,PICK=code,ONCE={**M['ONCE'],'FILES':module}):
            relay,guest=self.guest('receive',b'0123456789abcdef',dst)
        self.handshake()
        request=b''.join(iter(lambda:relay.recv(8192),b''))
        self.assertEqual(b'X-Yudi-Space: 1\r\n' in request,not legacy)
        self.push(request)
        self.eth.send(self.frame(self.seq,self.ack,17))
        self.seq+=1
        answer=b''
        for _ in range(300):
            sn,ack,flags,data=LINK['recv_tcp'](self.eth,self.addr)
            self.assertFalse(flags&4)
            if data:
                self.assertEqual(sn,self.ack)
                answer+=data
                self.ack+=len(data)
            if flags&1:
                self.ack+=1
                break
            if data:
                self.eth.send(self.frame(self.seq,self.ack,16))
        else:
            self.fail('missing response FIN')
        header,body=answer.split(b'\r\n\r\n',1)
        expected=[] if legacy else [b'X-Yudi-Space: '+str(level).encode()]
        self.assertEqual([r for r in header.splitlines() if r.startswith(b'X-Yudi-Space')],expected)
        self.assertEqual(body,P['FLOW']['DATA'])
        relay.sendall(header+b'\r\n\r\n'+(b'' if cancel else body))
        relay.shutdown(socket.SHUT_WR)
        self.assertEqual(guest.wait(timeout=5),7 if cancel else 0)
        self.assertEqual(guest.stderr.read(),b'' if legacy else [b'unknown\n',b'',b'low\n',b'critical\n'][level])
        self.eth.send(self.frame(self.seq,self.ack,16))
        self.assertEqual(self.picker.wait(timeout=5),0)
        self.assertFalse(list(self.dir.glob('.yudi-receive-*')))
        self.assertEqual(self.src.read_bytes(),body)
        if cancel:
            self.assertFalse(dst.exists())
        else:
            self.assertEqual(dst.read_bytes(),body)
        self.reject(self.frame(port=self.port+1))

    def test_real_measure(self):
        v=os.statvfs(self.src)
        free=v.f_bavail*v.f_frsize
        self.case(level=3 if free<=256<<20 else 2 if free<=1<<30 else 1)

    def test_zip_send(self):
        with patch.dict(H.guest.__globals__,ONCE={**M['ONCE'],'FILES':self.unpacked}):
            H.exchange(self,True)

    def test_zip_without_volume(self):
        self.case(65536,0,missing=True)

    def test_mismatch_not_low(self):
        self.case(1,0,different=True)

    def test_failed_measure(self):
        self.case('io',0)

    def test_low_confirm(self):
        self.case(262144,2)

    def test_critical_cancel(self):
        self.case(65536,3,cancel=True)

    def test_existing_client(self):
        self.case(1,legacy=True)

    def test_critical_battery_stays_blocked(self):
        self.boot(low=True)


if __name__=='__main__':
    unittest.main()
