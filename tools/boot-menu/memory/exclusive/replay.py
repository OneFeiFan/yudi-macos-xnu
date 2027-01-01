#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Boot the candidate GKI up to the memory report only. No disk or networking."""
from hashlib import sha256
from pathlib import Path
import argparse
import os
import re
import selectors
import struct
import subprocess as sp
import tempfile
import time

def checked(condition, note):
    if not condition:
        raise ValueError(note)

def boot(image, root, case, data, size, model, expected, amount, claim=False, reserved=0, keep=False, extra=""):
    dt = root/'virt.dtb'
    rd = root/'initrd'
    rd.write_bytes(data)
    qemu = ['qemu-system-aarch64', '-m', str(size)+'G', '-cpu', 'max', '-smp', '2',
            '-nodefaults', '-nographic', '-monitor', 'none', '-nic', 'none', '-no-reboot']
    machine = 'virt,gic-version=3'
    sp.run(qemu+['-machine',machine+',dumpdtb='+str(dt)],check=True,stderr=sp.PIPE)
    sp.run(['fdtput','-t','s',dt,'/','model',model],check=True)
    sp.run(['fdtput','-t','s',dt,'/','compatible','qcom,cape-mtp','linux,dummy-virt'],check=True)
    # Match the tablet's measured free pages rather than modelling all
    # 16 GiB as usable. This is a budget fixture, not the tablet DT.
    if reserved:
        node='/reserved-memory'
        def put(*args):
            sp.run(['fdtput',*map(str,args)],check=True)
        put('-p','-t','i',dt,node,'#address-cells',2)
        put('-t','i',dt,node,'#size-cells',2)
        put(dt,node,'ranges')
        if LEAN:
            # Yudi 16 GiB /reserved-memory reusable regions (MiB). The generic
            # virt fixture folds all but the default 16 MiB CMA into its fixed
            # reservation, hiding the early sizing change from both boots.
            regions = {
                'adsp_heap_region':12, 'audio_cma_region':28, 'cdsp_eva_region':4,
                'cnss_wlan_region':32, 'demura_heap_region':256, 'linux,cma':32,
                'mem_dump_region':48, 'non_secure_display_region':512,
                'qseecom_region':36, 'qseecom_ta_region':32, 'sdsp_region':8,
                'sp_region':16, 'user_contig_region':64, 'va_md_mem_region':16,
            }
            reserved -= sum(regions.values()) - 16
            for name, mib in regions.items():
                region = node+'/'+name
                put('-p','-t','s',dt,region,'compatible','shared-dma-pool')
                put(dt,region,'reusable')
                if name == 'linux,cma':
                    put(dt,region,'linux,cma-default')
                if name != 'va_md_mem_region':
                    put('-t','i',dt,region,'alignment',0,4<<20)
                high = name in ('demura_heap_region','mem_dump_region','va_md_mem_region')
                put('-t','x',dt,region,'alloc-ranges',int(high),0,
                    'fffffffe' if high else '0','ffffffff')
                put('-t','i',dt,region,'size',0,mib<<20)
        put('-p','-t','x',dt,node+'/fixture@90000000','reg',0,'90000000',0,
            format(reserved<<20,'x'))
    finish=rb'FOX_VM (PASS|FAIL)[^\n]*\n' if claim else rb'Memory: \d+K/\d+K available.*\n'
    rdinit='foxcheck' if claim else 'none'
    cmd = qemu+['-machine',machine,'-dtb',dt,'-kernel',image,'-initrd',rd,'-serial','stdio',
                '-append','earlycon=pl011,0x09000000 console=ttyAMA0 loglevel=8 nokaslr rdinit=/'+rdinit+' panic=-1'+(' swiotlb=noforce disable_dma32=on' if reserved else '')+(' retain_initrd' if keep else '')+extra]
    with sp.Popen(cmd, stdout=sp.PIPE, stderr=sp.STDOUT) as proc:
        log = b''
        try:
            until = time.monotonic()+(480 if claim else 75)
            with selectors.DefaultSelector() as poll:
                poll.register(proc.stdout,selectors.EVENT_READ)
                while time.monotonic()<until:
                    if not poll.select(.5):
                        continue
                    chunk = os.read(proc.stdout.fileno(),8192)
                    if not chunk:
                        break
                    log += chunk
                    if re.search(finish+rb'|Kernel panic|Internal error:',log):
                        break
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(3)
                except sp.TimeoutExpired:
                    proc.kill()
    lines=log.decode(errors='replace').splitlines()
    if claim:
        for s in lines:
            if re.search('panic|FOX_VM|fki:|[Ee]rror|[Ff]ailed|[Rr]amdisk|[Ii]nitram|[Ii]nit process|foxcheck|[Uu]nknown symbol|invalid module|Invalid module',s):
                print(s[:260],flush=True)
    if amount==12608:
        checked(any('Dentry cache hash table entries: 524288 ' in s for s in lines),'dentry size')
        checked(any('Inode-cache hash table entries: 262144 ' in s for s in lines),'inode size')
    elif case in ('ordinary-android','tablet-like-control'):
        checked(any('Dentry cache hash table entries: 2097152 ' in s for s in lines),'default dentry size')
        checked(any('Inode-cache hash table entries: 1048576 ' in s for s in lines),'default inode size')
    facts=[s for s in lines if 'FKI_FOX1' in s or 'Memory: ' in s or 'FOX_VM ' in s]
    print(case, *facts, sep='\n  ',flush=True)
    if not any('Memory:' in s and 'available' in s for s in facts):
        raise RuntimeError('early boot failed: '+str(lines[-8:]))
    joined='\n'.join(facts)
    match=re.search(r'Memory: (\d+)K/(\d+)K available',joined)
    checked(match and 'Internal error:' not in str(log) and 'Kernel panic' not in str(log),case)
    checked(('early='+expected in joined) if expected else ('early=' not in joined),case+' identity')
    reservations=re.findall(r'reserved_mib=(\d+)',joined)
    if LEAN and case == 'tablet-like-orangefox':
        checked('FKI_FOX1 cma=mem_dump_region kib=49152 kept_kib=49152' in joined,
                'preserve the vendor dump table for CNSS')
    if LEAN and amount:
        # At least the target, in whole sections. The pieces are in the log.
        checked(len(reservations)==1 and int(reservations[0])>amount and int(reservations[0])%128==0,case+' lean pool')
        LEAN['pool']=int(reservations[0])
    else:
        checked(reservations==([str(amount)] if amount is not None else []),case+' pool')
    if extra:
        checked('reserved_mib=0 reason=legacy' in joined, case+' must reject legacy options')
    if claim:
        checked('FOX_VM PASS pool_mib='+str(amount)+' claims=2' in joined,
                'guest exercise incomplete: '+str(lines[-14:]))
    return int(match[1])

# Set for a kernel built as "12608+", with the pool of the last boot.
LEAN={}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('kernel',type=Path)
    ap.add_argument('boot',type=Path)
    ap.add_argument('inputs',type=Path)
    ap.add_argument('--claim',type=Path,help='QEMU-only test cpio instead of the boot matrix')
    ap.add_argument('--budget',choices=['before','after'],help='replay the measured REC headroom')
    args=ap.parse_args()
    mib=int((args.kernel/'exclusive-mib').read_text())
    image=args.kernel/'out/dist/Image'
    if (args.kernel/'exclusive-lean').exists():
        LEAN['pool']=0
        checked(not args.claim,'the handoff test needs a pool of known size')
    data=args.inputs
    vendor=(data/'vendor_boot.rd').read_bytes()
    fox=(data/'recovery.rd').read_bytes()
    start,end=struct.unpack('>QQ',(data/'initrd-range').read_bytes())
    # A kernel for another recovery image says which one (fox.py).
    known=args.kernel/'fox-ramdisk'
    known=known.read_text().split()[3] if known.exists() else 'ea51b374dd5efb32dc569e78405113bd9b038c7c2a0d95ff5ecc9bf9b4c3433c'
    checked(sha256(fox).hexdigest()==known,'recovery')
    checked(sha256(vendor).hexdigest()=='51474d9230eb15b4d76dc5017e99005f63dadb2d0da4fce3147ea96eb16f59aa','vendor')
    with args.boot.open('rb') as f:
        head=f.read(4096)
        checked(head.startswith(b'ANDROID!') and struct.unpack_from('<I',head,40)[0]==4,'boot')
        k,r=struct.unpack_from('<II',head,8)
        f.seek(4096+((k+4095)//4096)*4096)
        generic=f.read(r)
        checked(len(generic)==r==1867873,'generic')
    normal=vendor+generic
    pad=end-start-len(normal)-len(fox)
    checked(0<=pad<=65536,'initrd shape')
    # Do not use any serials or boot properties from the real device.
    tail=bytes(pad)
    combined=vendor+fox+generic+tail
    bad=bytearray(combined)
    bad[len(vendor)+len(fox)-1]^=1
    model='Yudi based on Qualcomm Technologies, Inc SM8475'
    print('initrd',len(normal),len(fox),pad,end-start,flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        def run(case, blob, outcome='unmatched', expected=None, size=16, name=model):
            return boot(image,Path(tmp),case,blob,size,name,outcome,expected)
        if args.budget:
            checked(mib in (8704,12608) and not args.claim,'invalid budget target')
            def fixture(case, blob, amount, keep=False, reserved=1647, identity='matched'):
                return boot(image,Path(tmp),case,blob,16,model,identity,amount,
                            reserved=reserved,keep=keep)
            baseline=fixture('tablet-like-control',bad,None,identity='unmatched')
            checked(abs(baseline-14626308)<4096,'fixture differs from measured free RAM')
            expected=mib if args.budget=='after' else 0
            actual=fixture('tablet-like-orangefox',combined,expected)
            if LEAN and expected:
                gain=(LEAN['pool']*1024-baseline+actual)//1024
                print('lean pool MiB',LEAN['pool'],'saved elsewhere MiB',gain,flush=True)
                checked(gain>=240 and actual>=1200*1024,'ordinary memory of the host')
                return
            checked(abs(baseline-actual-expected*1024+(18432 if expected==12608 else 0))<4096,'wrong budget delta')
            if expected:
                fixture('retain-initrd',combined,0,keep=True)
                fixture('under-budget',combined,0,reserved=1695)
            print('budget delta KiB',baseline-actual)
            return
        if args.claim:
            checked(0<args.claim.stat().st_size<=65536, 'test cpio')
            blob=combined[:-pad] if pad else combined
            blob+=sp.check_output(['lz4','-l','-c',str(args.claim)])
            boot(image,Path(tmp),'handoff',blob,16,model,'matched',mib,True)
            return
        run('ordinary-android',normal+tail)
        baseline=run('wrong-final-byte',bad)
        reserved=run('orangefox',combined,'matched',mib or None)
        checked(LEAN or abs(baseline-reserved-mib*1024+(18432 if mib==12608 else 0))<4096,'reservation accounting')
        if mib:
            for arg in ('fki.carve_mb=1024','fki.reserve_mb=256','fki_mapped_carve=256M@4G'):
                boot(image,Path(tmp),arg,combined,16,model,'matched',0,extra=' '+arg)
        run('other-model',combined,'',None,name='other')
        run('smaller-sku',combined,'matched',0 if mib else None,size=12)
        print('verified memory delta KiB',baseline-reserved)
if __name__=='__main__':
    main()
