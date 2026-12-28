# SPDX-License-Identifier: MIT
"""Exercise the paired AArch64 libslirp with a sequence of in-memory DHCP clients."""
import argparse
import hashlib
from ipaddress import IPv4Address
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
W=ROOT/'tools/boot-menu/wifi'
NET=ROOT/'tools/installer/network'
IP=lambda n: IPv4Address('192.168.77.'+str(n)).packed
EN=bytes.fromhex('02584e550001')
WL=bytes.fromhex('020000000007')
DISCOVER=runpy.run_path(str(NET/'check_dhcp.py'))['discover']()

def require(ok,why):
    if not ok: raise ValueError(why)

def query(mac,xid,requested=None):
    p=bytearray(DISCOVER)
    p[6:12]=p[70:76]=mac
    p[46:50]=struct.pack('!I',xid)
    if requested is not None:
        p[282:]=bytes.fromhex('350103 3204')+IP(requested)+bytes.fromhex('3604')+IP(1)+bytes.fromhex('3703010306 ff')
        p[16:18]=struct.pack('!H',len(p)-14)
        p[38:40]=struct.pack('!H',len(p)-34)
        p[24:26]=b'\0\0'
        total=sum(struct.unpack('!10H',p[14:34]))
        while total>65535: total=(total>>16)+(total&65535)
        p[24:26]=struct.pack('!H',total^65535)
    return struct.pack('!H',len(p))+p

def sequence(start):
    # Keep one instance alive for all clients. Include en0 returning and
    # stale requests for the reserved .3 and .4 addresses under the fix.
    rows=[]
    order=[EN,WL,EN]
    if start==16:
        order+=[bytes((2,0,0,0,1,i)) for i in range(2,16)]
    for i,mac in enumerate(order):
        address=start+(i-1 if i>=3 else (1 if i==1 else 0))
        for kind in (2,5):
            rows.append((mac,kind,address))
    if start==16:
        rows.extend([(WL,6,3),(WL,6,4)])
    return rows

def inspect(p,mac,xid,kind,target):
    require(len(p)>=285 and p[12:14]==b'\x08\0' and p[23]==17,'not a DHCP packet')
    require(p[46:50]==struct.pack('!I',xid) and p[70:76]==mac,'wrong transaction or MAC')
    options={}
    cursor=282
    while cursor<len(p):
        tag=p[cursor]; cursor+=1
        if tag==255: break
        if not tag: continue
        n=p[cursor]; cursor+=1
        options[tag]=p[cursor:cursor+n]; cursor+=n
    require(options.get(53)==bytes([kind]),f'wrong DHCP reply {options.get(53)}')
    if kind!=6:
        require(p[58:62]==IP(target),f'unexpected lease {IPv4Address(p[58:62])}')
        require(options.get(3)==IP(1) and options.get(6)==IP(3),'router or resolver changed')
        require(options.get(1)==bytes((255,255,255,0)),'unexpected netmask')

def harness(src):
    # Only the verified IPv4 configuration and callbacks enter this test.
    # Never execute open_link(), private_resolver(), the poll loop or mounts.
    begin=src.index('    SlirpConfig cfg = {')
    end=src.index('    if (!fixture && open_link()',begin)
    return '''#include <arpa/inet.h>
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include <slirp/libslirp.h>
static int64_t clock_ns(void *x){ return 5000000000; }
static ssize_t out(const void *p,size_t len,void *x){
    uint16_t n=htons(len);
    if (fwrite(&n,2,1,stdout)!=1) return -1;
    return fwrite(p,1,len,stdout);
}
static void ignore_fd(int fd,void *opaque){}
static void notify(void *opaque){}
static void error(const char *msg,void *opaque){fprintf(stderr,"%s\\\\n",msg);}
int main(void){
    int argc=2;
    const char *argv[]={"dhcp","192.168.77.3"};
    bool fixture=true,follow=true;
'''+src[begin:end]+'''
    SlirpCb cb={.send_packet=out,.clock_get_ns=clock_ns,.guest_error=error,
        .register_poll_fd=ignore_fd,.unregister_poll_fd=ignore_fd,.notify=notify};
    Slirp *s=slirp_new(&cfg,&cb,NULL);
    if (!s) return 1;
    uint8_t p[1024]; uint16_t len;
    while (fread(&len,2,1,stdin)==1) {
        size_t n=ntohs(len);
        if (n<282 || n>sizeof p || fread(p,1,n,stdin)!=n || p[23]!=17 ||
            p[34] || p[35]!=68 || p[36] || p[37]!=67 ||
            p[30]!=255 || p[31]!=255 || p[32]!=255 || p[33]!=255) return 2;
        slirp_input(s,p,n);
    }
    slirp_cleanup(s);
    return 0;
}
'''

def run(station,emulator,keep=None,same_run=None):
    src=NET/'xnu_net.c'
    require(hashlib.sha256(src.read_bytes()).hexdigest()=='3cb06df7d1f88679ccf9ba69a83b266321ebf319ebbd3913d2cfb0569125cad7','unreviewed xnu-net')
    network=station/'network'
    lib=station/'sys/usr/lib/aarch64-linux-gnu'
    inc=station/'sys/usr/include'
    for line in (W/'kit-network.sha256').read_text().splitlines():
        sha,name=line.split()
        if name.endswith('.0') or name.endswith('.6') or name.startswith('ld-linux'):
            if same_run is not None:
                # The network job's current distro libraries can differ from
                # the archived kit. Verify both copies against its receipt.
                expected=hashlib.sha256((same_run/name).read_bytes()).hexdigest()
                record=(same_run/'REC-NETWORK.sha256').read_text().splitlines()
                require(record.count(expected+'  ./'+name)==1,'not in network job: '+name)
                sha=expected
            require(hashlib.sha256((network/name).read_bytes()).hexdigest()==sha,'wrong '+name)
    slirp=network/'libslirp.so.0'
    (ROOT/'out').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT/'out',prefix='rec-wifi-dhcp-') as d:
        tmp=Path(d)
        candidate=tmp/'xnu_net.c'
        candidate.write_bytes(src.read_bytes())
        subprocess.run(['patch','--batch','--forward','--fuzz=0','-p1','-i',W/'xnu-net-route.patch'],cwd=tmp,check=True)
        flags=['aarch64-linux-gnu-gcc','-O2','-fPIE','-fstack-protector-strong','-D_FORTIFY_SOURCE=2',
            '-I'+str(inc/'aarch64-linux-gnu'),'-I'+str(inc),'-I'+str(inc/'libnl3'),
            '-Wall','-Werror','-Wno-unused-parameter','-DYUDI_REC_RESOLVER','-DYUDI_WIFI_ROUTE=1']
        ld=['-L'+str(station/'link'),'-Wl,-rpath-link,'+str(network),'-L'+str(lib),
            '-Wl,-rpath-link,'+str(lib),'-Wl,-z,now,-z,relro','-pie',slirp]
        loader=tmp/'ld-linux-aarch64.so.1'
        loader.write_bytes((network/loader.name).read_bytes())
        loader.chmod(0o700)
        binary=tmp/'xnu-net'
        subprocess.run([*flags,candidate,'-o',binary,*ld],check=True)
        print('AArch64 REC xnu-net',hashlib.sha256(binary.read_bytes()).hexdigest())
        for start,source in [(2,src),(16,candidate)]:
            fixture=tmp/'dhcp.c'
            fixture.write_text(harness(source.read_text()))
            subprocess.run([*flags,fixture,'-o',tmp/'test',*ld],check=True)
            rows=sequence(start)
            frames=b''.join(query(mac,101+i,None if kind==2 else addr)
                            for i,(mac,kind,addr) in enumerate(rows))
            actor=[emulator,'-strace',loader,'--library-path',network,tmp/'test']
            result=subprocess.run(actor,check=False,input=frames,capture_output=True,timeout=8)
            trace=result.stderr.decode('utf-8','replace')
            require(result.returncode==0,trace[-600:])
            require(not any(k+'(' in trace for k in ('socket','connect','sendto','bind','mount')),'unexpected real I/O')
            pos=0
            for i,(mac,kind,addr) in enumerate(rows):
                n=struct.unpack_from('!H',result.stdout,pos)[0]
                p=result.stdout[pos+2:pos+2+n]; pos+=n+2
                inspect(p,mac,101+i,kind,addr)
            require(pos==len(result.stdout),'unexpected trailing frames')
            if start==2:
                print('BASELINE: en0=.2 Wi-Fi=.3 DNS=.3 en0=.2 (collision confirmed)')
            else:
                print('WIFI-10 PASS: 16 distinct leases .16-.31, en0 reacquired .16, DHCP ACKs and NAK for .3/.4, gateway .1 DNS .3, no sockets')
                if keep:
                    keep.mkdir(exist_ok=False)
                    (keep/'requests.bin').write_bytes(frames)
                    (keep/'responses.bin').write_bytes(result.stdout)

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('station',type=Path)
    p.add_argument('emulator',type=Path)
    p.add_argument('--frames',type=Path)
    p.add_argument('--same-run-network',type=Path,
                   help='Verified network job directory used for this station')
    a=p.parse_args()
    if a.frames is not None and ROOT/'out' not in a.frames.resolve().parents:
        p.error('choose a fresh out/ directory for diagnostic frames')
    run(a.station.resolve(),a.emulator.resolve(),a.frames,a.same_run_network)
