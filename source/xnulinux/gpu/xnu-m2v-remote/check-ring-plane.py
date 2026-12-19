#!/usr/bin/env python3
"""Compile a real clear/padding exercise against a prebuilt Linux XR model."""
import os,re,subprocess,socket,sys,tempfile
from pathlib import Path
if len(sys.argv) not in (2,3):
    sys.exit("usage: check-ring-plane.py MODEL [LEGACY_MODEL]")
source=Path(__file__).resolve().parent
out=Path(sys.argv[1]).resolve()
old=Path(sys.argv[2]).resolve() if len(sys.argv)>2 else None
icd=Path(os.environ.get("YUDI_TEST_ICD","/usr/share/vulkan/icd.d/lvp_icd.x86_64.json"))
prog=(source/'surface.c').read_text()
prog=prog.replace('int main(int argc, char **argv) {','''#include <stdlib.h>
extern Xm2vTexture *xr_new_shared_plane(Xm2vDevice *,uint64_t,const Xm2vTextureDesc *,uint64_t,Xm2vBuffer **);
int main(int argc, char **argv) {''').replace('SIZE = 16384','SIZE = SPAN')
prog=prog[:prog.index('    buf = xm2v_buffer_new')]+prog[prog.index('    const Xm2vTextureDesc desc'):]
prog=prog.replace('    tex = xm2v_buffer_new_iosurface_plane(buf, &desc, 0, PITCH, false);','''    if(getenv("BAD_PLANE")){
        Xm2vTextureDesc bad=desc;
        bad.width=PITCH/4+1;
        buf=(Xm2vBuffer *)1;
        CHECK(!xr_new_shared_plane(dev,SIZE,&bad,PITCH,&buf) && !buf);
    }
    tex = xr_new_shared_plane(dev,SIZE,&desc,PITCH,&buf);
    CHECK(buf && xm2v_buffer_length(buf)==SIZE);
    unsigned char *base=xm2v_buffer_contents(buf);
    CHECK(base);
    memset(base,CANARY,SIZE);
    xm2v_buffer_did_modify_range(buf,0,SIZE);
    if(getenv("BUFFER_FIRST")){xm2v_buffer_release(buf);buf=NULL;}''')
exe=out/'plane-remote'
subprocess.run(['cc','-O2','-Wall','-Werror','-I'+str(source/'../xnu-cpu-metal/src/xnu-m2v-bridge/include'),'-x','c','-','-L'+str(out),'-lxnu_m2v_remote',r'-Wl,-rpath,$ORIGIN','-o',str(exe)],input=prog,text=True,check=True)
def check(role,hostfolder,extra):
 env=dict(os.environ, YUDI_M2V_TRACE='1',XR_TEST_SCATTER='1',VK_DRIVER_FILES=str(icd),VK_ICD_FILENAMES=str(icd),**extra)
 for name in ('YUDI_M2V_LD','YUDI_M2V_LIB','XM2V_LOCAL_FD','YUDI_M2V_MULTI'):env.pop(name,None)
 ch1,ch2=socket.socketpair(type=socket.SOCK_SEQPACKET)
 with ch1,ch2,tempfile.TemporaryDirectory() as tmp,(out/(role+'.log')).open('w+') as log:
    def run(binary,ch):
        child=subprocess.Popen([binary,'libvulkan.so.1',icd,tmp],pass_fds=[ch.fileno()],stderr=log,stdout=log,env=dict(env,XR_MODEL_FD=str(ch.fileno())))
        ch.close()
        return child
    host=run(hostfolder/'xm2v-model',ch2)
    guest=run(exe,ch1)
    try:
        rc=guest.wait(timeout=22);rh=host.wait(timeout=12)
    finally:
        for child in (guest,host):
            if child.poll() is None:child.kill();child.wait()
    log.seek(0); text=log.read()
    assert rc==rh==0, (rc,rh,text[-1700:])
    assert text.count("padding=ok tail=ok")==2
    assert "pending=0 dead=0" in text
    stats={op:int(n) for op,n in re.findall(r'm2v_query .*? op=(\S+) requests=(\d+)',text)}
    assert stats['buffer_shared']==(1+int('BAD_PLANE' in extra)),stats
    assert stats.get('buffer_new_iosurface_plane',0)==int(role=='legacy'),stats
    assert text.count('shared map token=')==1
    if role!='legacy':
        timing=[dict(re.findall(r'(\w+)=(\d+)',l)) for l in text.splitlines() if l.startswith('m2v_plane ')]
        assert timing and timing[-1]['calls']==timing[-1]['guest_calls']=='1',timing
        t=timing[-1]
        assert 0 <= int(t['reader_lock_us']) <= int(t['rx_us'])
        assert int(t['guest_us'])==sum(int(t[f+'_us']) for f in ['lock','map','send','rx','wake'])
        assert int(t['service_us'])>=sum(int(t[f+'_us']) for f in ['bind','create','grant','reply'])
    print('PASS',role,'2 clear frames and padding, shared',stats['buffer_shared'],'separate plane',stats.get('buffer_new_iosurface_plane',0))
check('joint',out,{})
check('invalid_then_reuse',out,{'BAD_PLANE':'1','BUFFER_FIRST':'1'})
if old:check('legacy',old,{})

