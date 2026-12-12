#!/usr/bin/env python3
"""Use an isolated yudi host --socket instance. No BO allocations or submissions."""
import socket
import struct
import sys

header = struct.Struct("<QIIIiQQII")
init = struct.pack("<IIQQQQQ",2,0,16,1,6,2,64)
sequence = 0
live = set()

def receive(sock, count):
    result = sock.recv(count, socket.MSG_WAITALL)
    if len(result) != count:
        raise RuntimeError("short reply")
    return result

def request(sock, op, client=0, arg=0, payload=b""):
    global sequence
    sequence += 1
    data = header.pack(sequence, 0x4d52444e, op, client, 0, arg, 0, len(payload), 0) + payload
    sock.sendall(struct.pack("<I", len(data))+data)
    size, = struct.unpack("<I",receive(sock,4))
    if not header.size <= size <= header.size + len(payload):
        raise RuntimeError(f"incorrect response size {size}")
    seq, magic, what, cid, status, _, _, n, _ = header.unpack_from(receive(sock, size))
    if (seq, magic, what, n) != (sequence,0x4d52444e,op,size-header.size) or (op != 1 and cid!=client):
        raise RuntimeError("unexpected reply")
    if status:
        raise RuntimeError(f"op={op} client={cid} status={status} live={len(live)}")
    return cid

def open_context(s):
    cid = request(s,1,arg=1)
    if cid == 0 or cid in live:
        raise RuntimeError("invalid live ID")
    live.add(cid)
    request(s,3,cid,0x4b,init)
    return cid

def close_context(s,cid):
    request(s,2,cid)
    live.remove(cid)

with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(30)
    s.connect(sys.argv[1])
    try:
        for _ in range(33):
            last = open_context(s)
        print("CONTEXT_INIT_OK concurrent=33 last_client=", last,flush=True)
        close_context(s,last)
        again = open_context(s)
        print("CONTEXT_REOPEN_OK concurrent=33 client=",again,flush=True)
    finally:
        for cid in sorted(live,reverse=True):
            close_context(s,cid)
print("CONTEXT_CLOSE_OK live=0 transactions=",sequence)
