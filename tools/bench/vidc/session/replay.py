#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Bounded loopback check. No device, media decoder or non-local endpoint."""
import socket
import struct
import subprocess as sp
from pathlib import Path

def start():
    proc=sp.Popen(['./replay-stream','::1'],stdout=sp.PIPE,stderr=sp.PIPE)
    assert proc.stdout.readline()==b'YUDI_SESSION_READY\n'
    return proc

def packet(mode,i):
    data=Path(f'{mode}-{i}.bin').read_bytes()
    return struct.pack('!IIII',0x59564431,mode,i,len(data))+data

def receive(stream,mode,i):
    h=stream.read(16)
    assert struct.unpack('!IIII',h)==(0x594e5631,mode,i,368640)
    assert stream.read(368640)==Path(f'{mode}-{i}.raw').read_bytes()

with start() as p:
    for mode in (1,2):
        with socket.create_connection(('::1',43791),timeout=3) as s,s.makefile('rb') as stream:
            for i in range(8):
                s.sendall(packet(mode,i))
                if i>=5:
                    receive(stream,mode,i-5)
            for i in range(3,8):
                receive(stream,mode,i)
    assert p.wait(4)==0
for bad in (packet(1,1),packet(2,0),packet(1,0)[:-5],packet(1,0)[:-1]+bytes([packet(1,0)[-1]^1])):
    with start() as p:
        with socket.create_connection(('::1',43791),timeout=3) as s:
            s.sendall(bad)
        assert p.wait(4)==2
print('YUDI_STREAM_REPLAY frames=16 bad_order=reject bad_mode=reject short=reject changed=reject')
