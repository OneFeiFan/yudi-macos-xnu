#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Optional b87b688d end-to-end file bodies. Emulate menu and owner replies locally."""
import argparse
import io
import os
from pathlib import Path
import runpy
import socket
import subprocess as sp
import sys
import tempfile
import zipfile

T=runpy.run_path(str(Path(__file__).with_name('test_rec_file_workday.py')))
ABI=runpy.run_path(str(Path(__file__).with_name('test_fox_file_authorize.py')))['INHERIT']
EXPECTED={
    'ld-linux-aarch64.so.1':'acdf33063ca493829e874f3f458e6f4f7d5fbb7ced05837a10a09d246a277455',
    'libc.so.6':'6eed7e5389a9d692988c624d153b1b963a3d4a8759985b0d6db215c7514f7c4e',
    'libcrypto.so.3':'dfcf0d909d6c3ea0ad05410d54504d2fb92a45a96d1d2918cd40f3e67b0a2ee4',
    'yudi-file-picked':'5d54dd937d7184855bffaf19c2602ee43ded7bb967a10be5880a003a3e1b50bc'}


def fixture(top,loader,case,guest_rc,host_rc):
    root=top/case
    box=root/'inbox'
    root.mkdir(mode=0o700)
    box.mkdir(mode=0o700)
    path=root/'draft.txt'
    path.write_bytes(T['DATA'])
    (root/'draft.txt.next').write_bytes(T['NEW'])
    token=os.urandom(8).hex().encode()
    ctl,server=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
    with ctl,server:
        ctl.settimeout(6)
        r,w=os.pipe()
        selected=os.open(box,os.O_RDONLY|os.O_DIRECTORY)
        work=os.open(root,os.O_RDONLY|os.O_DIRECTORY)
        fds=(selected,r,server.fileno(),work)
        args=[sys.executable,'-IB','-c',ABI,*map(str,fds),*loader,'receive','15','1']
        try:
            os.write(w,token)
            host=sp.Popen(args,cwd=root,pass_fds=fds,stdin=sp.PIPE,stdout=sp.PIPE,stderr=sp.PIPE)
        finally:
            for fd in [r,w,selected,work]:
                os.close(fd)
        server.close()
        def ack(verb,state,serial):
            request=ctl.recv(64)
            generation=serial.to_bytes(4,'big')
            assert len(request)==13 and request[:5]==verb+generation
            ctl.sendall(verb+bytes([state])+generation)
        with host:
            host.stdin.write(b'ALLOW copy.bin\n')
            host.stdin.flush()
            ack(b'S',0,0)
            ack(b'G',1,1)
            guest=sp.run(['/usr/bin/perl','-e',T['FRAME'],top/'client',path,case],
                         cwd=root,input=token+b'\n',capture_output=True,timeout=6)
            assert guest.returncode==guest_rc and not guest.stdout+guest.stderr,case
            if host_rc:
                ack(b'X',5,1)
            else:
                ack(b'D',4,1)
            assert host.wait(timeout=6)==host_rc
            result=host.stdout.read()
            assert result==(b'FILE7 revoked\n' if host_rc else b'FILE7 confirmed\n')
            assert not host.stderr.read()
        assert not (root/'selected.sock').exists()
        assert T['reopen'](path)==T['digest'](T['DATA' if case=='stable' else 'NEW'])
        if host_rc:
            assert not list(box.iterdir())
        else:
            assert list(box.iterdir())==[box/'copy.bin']
            assert T['reopen'](box/'copy.bin')==T['digest'](T['DATA'])
        print(case,'guest',guest_rc,'arm_controller',host_rc,'no_partial=yes',flush=True)


def trial(args,top):
    kit=args.session/'installer'
    for name,sha in EXPECTED.items():
        src=kit/('rec-files' if name=='yudi-file-picked' else 'rec-radio/station/run')/name
        body=src.read_bytes()
        assert T['digest'](body)==sha
        dst=top/name
        dst.write_bytes(body)
        dst.chmod(0o700 if name.startswith('ld-') else 0o600)
    recipe=runpy.run_path(str(T['FILES']/'workday/stage.py'))
    archive=args.zip.read_bytes()
    T['baseline'].__globals__['PRIVATE']=str(args.session)
    assert recipe['project'](T['baseline']())==archive
    with zipfile.ZipFile(io.BytesIO(archive)) as z:
        (top/'client').write_bytes(z.read(recipe['CLIENT']))
    loader=[args.qemu,top/'ld-linux-aarch64.so.1','--library-path',top,top/'yudi-file-picked']
    for case,guest,host in [('stable',0,0),('middle',7,1),('ack',8,0),('same-length-ack',8,0)]:
        fixture(top,loader,case,guest,host)


if __name__=='__main__':
    if not __debug__ or os.geteuid()==0:
        raise SystemExit('use a normal user with assertions enabled')
    parser=argparse.ArgumentParser()
    for name in ('session','qemu','zip'):
        parser.add_argument(name,type=lambda item:Path(item).resolve(strict=True))
    args=parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        trial(args,Path(folder).resolve())
