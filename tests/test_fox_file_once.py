#!/usr/bin/env python3
"""FILE-4: private AF_UNIX only, short-lived synthetic files and mocked chooser."""
import hashlib
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT / "tools/boot-menu/files"
OUT = ROOT / "out/rec-files-user-1228"
DATA = "写作 — 数据\n".encode() + bytes(range(256)) * 291
HEADER = b" /v1/file HTTP/1.1\r\nHost: 192.168.77.4:8080\r\nAuthorization: Bearer "
TRAMPOLINE = """
import os,sys
import fcntl
a,b=map(int,sys.argv[1:3])
if a>=0: a=fcntl.fcntl(a,fcntl.F_DUPFD_CLOEXEC,7)
if b>=0: b=fcntl.fcntl(b,fcntl.F_DUPFD_CLOEXEC,7)
if a>=0: os.dup2(a,3)
if b>=0: os.dup2(b,4)
os.execv(sys.argv[3],sys.argv[3:])
"""
GUEST = r"""
use strict;
require $ARGV[0];
my ($path, $code, $fault) = map {chomp; $_} <STDIN>;
*YudiFiles::choose = sub {
    die if $fault eq "cancel";
    return ($path, $code);
};
my $sync = \&YudiFiles::durable;
*YudiFiles::durable = sub {
    die if ($fault eq 'sync' && -f $_[0]) || ($fault eq 'dir' && -d $_[0]);
    $sync->(@_);
};
exit YudiFiles::run($ARGV[1],$ARGV[2]);
"""
WRAPS = r"""
#include <unistd.h>
#include <sys/stat.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
int __real_fsync(int);
ssize_t __real_write(int,const void*,size_t);
int __wrap_fsync(int fd) {
    struct stat st; const char *f=getenv("REPLAY");
    if (f && !fstat(fd,&st) && !strcmp(f,S_ISDIR(st.st_mode)?"dir":"sync")) {
        errno=EIO;return -1;
    }
    return __real_fsync(fd);
}
ssize_t __wrap_write(int fd,const void *data,size_t n) {
    struct stat st; const char *f=getenv("REPLAY");
    if (f && !strcmp(f,"full") && !fstat(fd,&st) && S_ISREG(st.st_mode)) {
        if (st.st_size>0) {errno=ENOSPC;return -1;}
        if (n>7) n=7;
    }
    return __real_write(fd,data,n);
}
"""


def command(a, b, args):
    return [sys.executable, "-I", "-S", "-c", TRAMPOLINE, str(a), str(b), *args]


class Once(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OUT.mkdir(parents=True,exist_ok=True)
        tmp=tempfile.TemporaryDirectory(dir=OUT)
        cls.addClassCleanup(tmp.cleanup)
        cls.binary=Path(tmp.name)/'exchange'
        subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror',FILES/'exchange.c',
                        '-x','c','-','-lcrypto','-Wl,--wrap=fsync,--wrap=write','-o',cls.binary],
                       input=WRAPS,text=True,check=True,env=dict(os.environ,TMPDIR=tmp.name))

    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=OUT)
        self.addCleanup(tmp.cleanup)
        self.dir=Path(tmp.name)
        self.link=self.dir/'selected.sock'
        self.inbox=self.dir/'inbox'
        self.inbox.mkdir(mode=0o700)
        self.src=self.dir/'我选的 文件.txt'
        self.dst=self.inbox/'新副本 文档.txt'
        self.src.write_bytes(DATA)

    def start(self, direction, *, fd=False, grant=True, ttl=5, fail='', arm=False, path=None):
        target=path or (self.src if direction=='send' else self.dst)
        args=[self.binary]
        if arm:
            lib=Path(os.environ['YUDI_RADIO_LIBS']).resolve()
            args=[os.environ['QEMU_AARCH64'], lib/'ld-linux-aarch64.so.1',
                  '--library-path', lib, os.environ['YUDI_EXCHANGE_ARM64']]
        args.extend([direction,str(ttl)])
        selected=-1
        if fd:
            selected=os.open(target if direction=='send' else target.parent,os.O_RDONLY)
            auth='ALLOW' if direction=='send' else 'ALLOW '+target.name
        else:
            args.append('--path')
            auth='ALLOW '+str(target)
        r,w=os.pipe()
        proc=subprocess.Popen(command(selected,w,args),stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              pass_fds=tuple(i for i in (selected,w) if i>=0),
                              cwd=self.dir,env=dict(os.environ,REPLAY=fail))
        if selected>=0: os.close(selected)
        os.close(w)
        def cleanup():
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            for stream in [proc.stdin,proc.stdout,proc.stderr]: stream.close()
        self.addCleanup(cleanup)
        proc.stdin.write(((auth if grant else 'CANCEL')+'\n').encode())
        proc.stdin.flush()
        try:
            self.assertTrue(select.select([r],[],[],6)[0])
            token=os.read(r,64).strip()
        finally:
            os.close(r)
        return proc,token

    def check_status(self, proc, code):
        self.assertEqual(proc.wait(timeout=6),code)
        log=proc.stdout.read()+proc.stderr.read()
        self.assertNotIn(self.src.name.encode(),log)
        self.assertNotIn(self.dst.name.encode(),log)
        self.assertFalse(self.link.exists())
        self.assertFalse(list(self.inbox.glob('.yudi-*')))
        return log

    def guest(self, action, tok, failure='', channel=False, path=None):
        target=path or (self.src if action=='send' else self.dst)
        with socket.socket(socket.AF_UNIX) as conn:
            if channel: conn.connect(str(self.link))
            port=conn.fileno() if channel else -1
            args=['/usr/bin/perl','-e',GUEST,FILES/'choose.pl',action,
                  '--channel-fd' if channel else '--private-socket']
            p=subprocess.run(command(port,-1,args),cwd=self.dir,
                             pass_fds=(port,) if channel else (),capture_output=True,
                             input=os.fsencode(target)+b'\n'+tok+b'\n'+failure.encode()+b'\n',timeout=6)
        self.assertNotIn(tok,p.stdout+p.stderr)
        self.assertNotIn(target.name.encode(),p.stdout+p.stderr)
        self.assertEqual(p.stderr,b'')
        return p.returncode

    def roundtrip(self,arm):
        p,k=self.start('send',fd=True,arm=arm)
        self.assertRegex(k,rb'^[0-9a-f]{16}$')
        self.assertEqual(self.guest('receive',k,channel=True),0)
        self.assertIn(b'sent',self.check_status(p,0))
        self.assertEqual(self.dst.read_bytes(),DATA)
        self.dst=self.inbox/'收到文件.txt'
        p,k2=self.start('receive',arm=arm)
        self.assertNotEqual(k,k2)
        self.assertEqual(self.guest('send',k2),0)
        self.assertIn(b'published',self.check_status(p,0))
        self.assertEqual(self.dst.read_bytes(),DATA)
        self.assertEqual(self.src.read_bytes(),DATA)

    def test_roundtrip(self): self.roundtrip(False)

    @unittest.skipUnless(os.getenv('YUDI_EXCHANGE_ARM64'),'optional ARM64 station')
    def test_arm64_roundtrip(self): self.roundtrip(True)

    def test_wrong_token_and_cancellation(self):
        p,k=self.start('send',grant=False)
        self.assertEqual(k,b'')
        self.check_status(p,1)
        for case in ('user','code','owner','exit'):
            p,k=self.start('receive')
            if case in ('owner','exit'):
                if case=='exit': p.stdin.close()
                else:
                    p.stdin.write(b'CANCEL\n')
                    p.stdin.flush()
            else:
                if case=='code': k=(b'0' if k[0]!=48 else b'1')+k[1:]
                self.assertNotEqual(self.guest('send',k,'cancel' if case=='user' else ''),0)
            self.assertNotIn(k,self.check_status(p,1))
            self.assertFalse(self.dst.exists())

    def test_inflight_cancel_and_deadline(self):
        for case in ('cancel','expire'):
            p,k=self.start('receive',ttl=1 if case=='expire' else 5)
            with socket.socket(socket.AF_UNIX) as c:
                c.connect(str(self.link))
                c.sendall(self.put(k,b'x'*500)+b'xx')
                for _ in range(100):
                    if list(self.inbox.glob('.yudi-in-*')): break
                    time.sleep(.005)
                self.assertTrue(list(self.inbox.glob('.yudi-in-*')))
                self.assertFalse(self.link.exists())
                if case=='cancel': p.terminate()
                self.check_status(p,1)
                self.assertFalse(self.dst.exists())

    @staticmethod
    def put(k,data):
        return (b'PUT'+HEADER+k+b'\r\nContent-Length: '+str(len(data)).encode()+
                b'\r\nX-Yudi-SHA256: '+hashlib.sha256(data).hexdigest().encode()+
                b'\r\nConnection: close\r\n\r\n')

    def test_truncation_digest_extra_and_wrong_direction(self):
        for data in (b'ab',b'bad',b'abcd'):
            p,k=self.start('receive',fd=True)
            with socket.socket(socket.AF_UNIX) as c:
                c.connect(str(self.link))
                c.sendall(self.put(k,b'abc')+data)
                c.shutdown(socket.SHUT_WR)
                self.check_status(p,1)
                self.assertFalse(self.dst.exists())
        p,k=self.start('send')
        self.assertNotEqual(self.guest('send',k),0)
        self.check_status(p,1)

    def test_changed_offer_and_empty_file(self):
        p,k=self.start('send')
        self.src.write_bytes(b'z'*len(DATA))
        self.assertNotEqual(self.guest('receive',k),0)
        self.check_status(p,1)
        self.assertFalse(self.dst.exists())
        self.src.write_bytes(b'')
        p,k=self.start('receive')
        self.assertEqual(self.guest('send',k),0)
        self.check_status(p,0)
        self.assertEqual(self.dst.read_bytes(),b'')

    def test_no_link_or_name_clobber(self):
        alias=self.dir/'alias'
        alias.symlink_to(self.inbox)
        for action,path in [('receive',alias/'dest'),('receive',self.src),
                            ('send',alias)]:
            p,k=self.start(action,path=path)
            self.assertFalse(k)
            self.check_status(p,1)
        p,k=self.start('send')
        self.assertNotEqual(self.guest('receive',k,path=alias/'dest'),0)
        self.check_status(p,1)
        p,k=self.start('receive')
        self.dst.write_bytes(b'late-owner')
        self.assertNotEqual(self.guest('send',k),0)
        self.check_status(p,1)
        self.assertEqual(self.dst.read_bytes(),b'late-owner')
        p,k=self.start('send')
        self.assertNotEqual(self.guest('receive',k),0)
        self.check_status(p,1)
        self.assertEqual(self.dst.read_bytes(),b'late-owner')
        self.assertEqual(self.src.read_bytes(),DATA)

    def test_sync_and_space_faults(self):
        for fault in ('full','sync','dir'):
            p,k=self.start('receive',fail=fault)
            self.assertNotEqual(self.guest('send',k),0)
            self.check_status(p,3 if fault=='dir' else 1)
            self.assertEqual(self.dst.exists(),fault=='dir')
        self.assertEqual(self.dst.read_bytes(),DATA)
        self.dst=self.inbox/'另一份.txt'
        for fault in ('sync','dir'):
            p,k=self.start('send')
            self.assertEqual(self.guest('receive',k,fault),3 if fault=='dir' else 1)
            self.check_status(p,0)
            self.assertEqual(self.dst.exists(),fault=='dir')
        self.assertEqual(self.dst.read_bytes(),DATA)


if __name__ == '__main__':
    unittest.main()
