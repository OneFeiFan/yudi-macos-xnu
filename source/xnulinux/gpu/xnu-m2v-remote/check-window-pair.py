#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Two real client libraries and two renderer processes, Linux XnuDrm model."""
from contextlib import ExitStack
from ctypes import CDLL, c_void_p, c_char_p, c_uint64, c_bool, string_at, memset, memmove, byref, create_string_buffer
import os, socket, subprocess, sys, tempfile, selectors, time, struct
from pathlib import Path

ROW, PITCH, HEIGHT = 268, 320, 41
SPAN = PITCH * HEIGHT
IMAGE = b''.join(bytes([i+1])*ROW + bytes([0xa5])*(PITCH-ROW) for i in range(HEIGHT))
KEY = (0xfae0f1, 0x6821)
HEADER = struct.Struct('<QIIIiQQII')
ALLOC, CLAIM = 0x594d325600000000, 0x594d325800000000

def check_primary_plane(fn, dev, buf, base, contents, release):
    """Reuse the exact transferred mapping as a refreshable BGRA root."""
    P, I = c_void_p, c_uint64
    # Xm2vTextureDesc for BGRA8Unorm, ShaderRead | PixelFormatView.
    desc = (I*10)(2, 80, ROW//4, HEIGHT, 1, 1, 1, 1, 0, 1|16)
    plane = fn('xm2v_buffer_new_iosurface_plane', P, P,P,I,I,c_bool)
    alloc = fn('xr_new_shared_plane', P, P,I,P,I,P)
    get = fn('xm2v_texture_get_bytes', c_bool, P,P,*([I]*10))
    drop = fn('xm2v_texture_release', None, P)
    modified = fn('xm2v_buffer_did_modify_range', None, P,I,I)
    def verify(tex, expected):
        pixels = create_string_buffer(ROW*HEIGHT)
        assert get(tex, pixels, ROW, 0, 0,0,0, ROW//4,HEIGHT,1, 0,0)
        assert pixels.raw == expected, 'incorrect texture contents'

    root = plane(buf, desc, 0, PITCH, False)
    assert root
    verify(root, b''.join(bytes([y+1])*ROW for y in range(HEIGHT)))
    # Read-only shader usage still requires CPU refresh by the new sole owner.
    rows = [bytes([160-y])*ROW for y in range(HEIGHT)]
    for y, row in enumerate(rows):
        memmove(base + y*PITCH, row, ROW)
    modified(buf, 0, SPAN)
    verify(root, b''.join(rows))
    refreshed = b''.join(row + bytes(PITCH-ROW) for row in rows) + bytes(16384-SPAN)
    assert string_at(base, 16384) == refreshed, 'refresh crossed visible rows'

    # A separate ordinary allocation may coexist without stealing this grant.
    ordinary = P()
    tex = alloc(dev, SPAN, desc, PITCH, byref(ordinary))
    assert tex and ordinary.value and ordinary.value != buf
    other = contents(ordinary)
    assert other and other != base
    memset(other, 0x75, SPAN)
    modified(ordinary, 0, SPAN)
    verify(tex, bytes([0x75])*(ROW*HEIGHT))
    drop(tex)
    release(ordinary)
    verify(root, b''.join(rows))
    assert string_at(base, 16384) == refreshed, 'ordinary plane disturbed the grant'
    drop(root)
    print('PASS transferred BGRA root, two versions, exact padding, separate plane and release')

def guest(folder, role, channel):
    sync = socket.socket(fileno=channel)
    sync.settimeout(12)
    lib = CDLL(str(folder/'libxnu_m2v_remote.so'))
    def fn(name, result, *args):
        f = getattr(lib, name)
        f.argtypes, f.restype = args, result
        return f
    P, I = c_void_p, c_uint64
    dev = fn('xm2v_device_open', P, c_char_p,c_char_p,c_char_p)(b'-',b'-',b'-')
    assert dev
    create = fn('xm2v_buffer_new', P, P,I,I,P)
    contents = fn('xm2v_buffer_contents', P, P)
    release = fn('xm2v_buffer_release', None, P)
    publish = fn('xr_surface_publish', c_bool, P,I,I,I,I,I,I)
    consume = fn('xr_surface_consume', P, P,I,I,I,P,I,I,I)
    def read(key=KEY, data=IMAGE):
        return consume(dev,*key,SPAN,data,ROW,PITCH,HEIGHT)
    def event(text):
        sync.sendall(text)
    def wait(text):
        assert sync.recv(48) == text
    if role == 'writer':
        wait(b'ready')
        for i in range(3):
            buf = create(dev, SPAN, 0, None)
            assert buf
            memmove(contents(buf), IMAGE, SPAN)
            assert not publish(buf,*KEY,SPAN,ROW,PITCH,HEIGHT+1)
            assert publish(buf,*KEY,SPAN,ROW,PITCH,HEIGHT)
            if i == 0:
                event(b'held')
                wait(b'release')
            release(buf)
            event(b'dropped')
            wait(b'next')
    else:
        event(b'ready')
        wait(b'held')
        assert not read()
        event(b'release')
        wait(b'dropped')
        assert not read((KEY[0]+1,KEY[1]))
        buf = None
        for j in range(25):
            buf = read()
            if buf:
                break
            time.sleep(.002)
        assert buf, 'missing retirement'
        base = contents(buf)
        actual = string_at(base,16384)
        assert actual == b''.join(bytes([i+1])*ROW + bytes(PITCH-ROW) for i in range(HEIGHT)) + bytes(16384-SPAN)
        assert not read(), 'duplicate transfer'
        check_primary_plane(fn, dev, buf, base, contents, release)
        release(buf)
        event(b'next')
        wait(b'dropped')
        time.sleep(.02)
        assert not read(data=bytes(SPAN)), 'stale pixel'
        event(b'next')
        wait(b'dropped')
        time.sleep(.35)
        assert not read(), 'expired transfer'
        event(b'next')
    fn('xm2v_device_release',None,P)(dev)

def run(folder, icd):
    folder=folder.resolve()
    with ExitStack() as stack:
        select = stack.enter_context(selectors.DefaultSelector())
        def pair():
            x,y=socket.socketpair(type=socket.SOCK_SEQPACKET)
            return stack.enter_context(x), stack.enter_context(y)
        env=dict(os.environ, VK_DRIVER_FILES=str(icd), VK_ICD_FILENAMES=str(icd),
                 YUDI_M2V_TRACE='1', YUDI_M2V_MULTI='1', XR_TEST_SCATTER='1')
        for name in ('YUDI_M2V_LD','YUDI_M2V_LIB','XM2V_LOCAL_FD'):
            env.pop(name,None)
        def start(cmd,fd,*other):
            proc=subprocess.Popen(cmd,env=dict(env,XR_MODEL_FD=str(fd.fileno())),
                 pass_fds=[s.fileno() for s in (fd,*other)])
            fd.close()
            def stop():
                if proc.poll() is None: proc.kill()
                proc.wait()
            stack.callback(stop)
            return proc
        cache=stack.enter_context(tempfile.TemporaryDirectory())
        fki,service=pair()
        fki.settimeout(8)
        host=start([folder/'xm2v-model','libvulkan.so.1',icd,cache],service)
        procs=[]
        for role,sync in zip(('writer','reader'),pair()):
            kernel,user=pair()
            procs.append(start([sys.executable,__file__,folder,role,str(sync.fileno())],user,sync))
            sync.close()
            select.register(kernel,selectors.EVENT_READ,role)
        serial=0
        source=None
        matched=0
        ordinary=0
        while select.get_map():
            ready=select.select(15)
            assert ready,'timeout'
            for key,_ in ready:
                c=key.fileobj
                data=c.recv(256)
                if not data:
                    select.unregister(c)
                    continue
                serial+=1
                op=HEADER.unpack(data)[2]
                method=HEADER.unpack(data)[5]
                fki.sendall(struct.pack('<Q',serial)+data[8:])
                packet=fki.recv(65536)
                assert HEADER.unpack_from(packet)[0]==serial
                c.sendall(data[:8]+packet[8:])
                if op==4 and method==CLAIM:
                    _,_,_,_,status,token,size,payload,_=HEADER.unpack_from(packet)
                    assert status==0 and size==16384, "miss misreported as transport failure"
                    if not token:
                        assert len(packet)==HEADER.size and not payload
                        continue
                if op==4 and not HEADER.unpack_from(packet)[4]:
                    marker,rights,_,_=socket.recv_fds(fki,1,1)
                    fd,=rights
                    try:
                        stat=os.fstat(fd)
                        ino=(stat.st_dev,stat.st_ino)
                        if method==ALLOC and key.data=='reader':
                            assert matched==1 and ino!=source, 'unexpected primary allocation'
                            ordinary+=1
                        if method==ALLOC and key.data=='writer':
                            source=ino
                        if method==CLAIM:
                            assert ino==source and key.data=='reader'
                            matched+=1
                        socket.send_fds(c,[marker],rights)
                    finally: os.close(fd)
        fki.close()
        for p in procs: assert p.wait(timeout=5)==0
        assert host.wait(timeout=6)==0 and matched==2 and ordinary==1
        print('PASS same file, two sessions, release gate, single claim, wrong key, padding, stale data, expiry')
if __name__=='__main__':
    if len(sys.argv)==4: guest(Path(sys.argv[1]),sys.argv[2],int(sys.argv[3]))
    else: run(Path(sys.argv[1]),Path(sys.argv[2]))
