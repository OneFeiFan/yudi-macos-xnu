#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise both ends without VIDC or any real network interface."""
from contextlib import contextmanager
from pathlib import Path
import socket
import struct
import subprocess as sp

@contextmanager
def server(mode):
    with sp.Popen(['./host-test', mode, '::1'],stdout=sp.PIPE,stderr=sp.STDOUT) as proc:
        try:
            assert proc.stdout.readline().startswith(b'YUDI_LINK_READY')
            yield proc
        finally:
            if proc.poll() is None:
                proc.terminate()

with server('deliver') as proc:
    with socket.create_connection(('::1',43790),timeout=3) as s:
        assert s.makefile('rb').read()==Path('guest.tgz').read_bytes()
    assert proc.wait(3)==0
with server('decode') as proc:
    out=sp.check_output(['./guest-test','::1','lo'],timeout=5)
    assert out.count(b'y=240 uv=120')==2
    assert proc.wait(3)==0
    print(out.decode().strip())
for size in [65536,19]:
    with server('decode') as proc:
        with socket.create_connection(('::1',43791),timeout=3) as s:
            s.sendall(struct.pack('!III',0x59564431,1,size))
        assert proc.wait(3)==71
with socket.socket(socket.AF_INET6,socket.SOCK_STREAM) as srv:
    srv.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1)
    srv.bind(('::1',43791))
    srv.listen(1)
    srv.settimeout(4)
    with sp.Popen(['./guest-test','::1','lo'],stdout=sp.PIPE,stderr=sp.STDOUT) as p:
        for kind in (1,2):
            conn,_=srv.accept()
            with conn,conn.makefile('rb') as f:
                sig,index,n=struct.unpack('!III',f.read(12))
                assert sig==0x59564431 and kind==index and len(f.read(n))==n
                conn.sendall(struct.pack('!III',0x594e5631,kind,368640))
                conn.sendall(bytes(368640 if kind==1 else 100))
        out=p.communicate(timeout=5)[0]
        assert p.returncode!=0 and b'mode=1 stage=5' in out and b'mode=2 stage=4' in out
print('YUDI_LINK_TEST delivery=verified hevc=ok heic=ok invalid_size=reject wrong_pixels=reject truncated=reject')
