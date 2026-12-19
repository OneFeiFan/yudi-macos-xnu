# SPDX-License-Identifier: GPL-2.0-or-later
import random,ctypes as c,struct
from pathlib import Path
u=c.c_uint64;p=c.c_void_p
wire=c.CDLL('./tests/wire.so').encode
wire.argtypes=[p,p,u,u,c.c_int]
wire.restype=u
lib=c.CDLL('./tests/pair.so')
render=lib.yudi_host_render_v1
render.argtypes=[u,p,p,u,u,p,p,p,p,u];render.restype=None
class H(c.Structure):
 _fields_=[('op',c.c_uint32),('pad',c.c_uint32),('n',u),('req',u)]
class Run(c.Structure):
 _fields_=[('header',H),('bytes',u),('calls',u),('ended',u),('error',c.c_int32),('progress',c.c_uint32)]
seen=(u*14).in_dll(lib,'SEEN')
fail=u.in_dll(lib,'FAIL')
schema=u.in_dll(lib,'yudi_host_render8_schema').value
assert c.sizeof(Run)==56
kinds=(c.c_ubyte*8)(0,13,2,2,3,8,13,7)
objs=(p*8)(0,*range(101,108))
stop=c.c_uint32(0)
def get(a,v=0,off=7,room=262144):
 out=c.create_string_buffer(224)
 n=wire(out,(u*7)(*a),off,room,v)
 return out.raw[:n]
def run(w,bad=0,key=schema,pos=2**64-11):
 c.memset(c.addressof(seen),0,c.sizeof(seen));fail.value=bad
 h=H.from_buffer_copy(w+bytes(24))
 if h.op>>31:h.n=h.req=0
 x=Run(h);cursor=u(pos);b=c.create_string_buffer(b'x'+w)
 render(key,c.byref(x),c.byref(b,1),len(w),pos,c.byref(cursor),c.byref(stop),objs,kinds,8)
 assert cursor.value==(pos+x.bytes)%2**64
 return x,list(seen)
def correct(a,off=7,room=262144,v=0,merged=True):
 w=get(a,v,off,room);x,d=run(w)
 assert (x.calls,x.bytes,x.error)==(1 if merged else (3 if v==4 else 2),len(w),0),(a,v,len(w),x.calls,x.error)
 assert (len(w)==40)==merged
 assert d==[1,101,0 if v==2 else 102,*a[:2],1,106 if v==5 else 101,*a[2:],12,0],(d,a)
 return w
a=[2**64-1,255,255,2**32-1,2**32-1,65535,2**32-1]
w=correct(a,262144-40,40)
for v in range(1,6):correct(a,v=v,merged=False)
for i in range(1,7):
 t=a.copy();t[i]+=1
 correct(t,merged=False)
for off in [262144-39,262144-32,262144-31]:correct(a,off,merged=False)
for room in [31,32,39]:correct(a,room=room,merged=False)
for n in range(8,40):
 x,d=run(w[:n]);assert not x.calls and not x.bytes and not any(d)
x,d=run(w,key=schema^1);assert not any(d) and not x.calls
x,d=run(struct.pack('<IIQQ',0x40000000,0,40,0)+w);assert not x.calls and not any(d)
for bad in [1,2]:
 x,d=run(w,bad);assert d[12]==12 and x.error==-1 and x.header.op==(123 if bad==1 else 135)
for field,code in [(4,1),(8,2)]:
 m=bytearray(w);struct.pack_into('<I',m,field,7)
 x,d=run(bytes(m));assert x.error==code and x.header.op==123
rng=random.Random(13)
for j in range(4096):
 arr=[rng.getrandbits(n) for n in (64,8,8,32,32,16,32)]
 correct(arr,off=rng.randrange(262144-40))
print('PASS 4096 actual client to Rust parameter comparisons, dependency retention, compact/legacy, encoder boundary, unbind, widths, ring end, publish, truncation, stale schema and failure attribution')
