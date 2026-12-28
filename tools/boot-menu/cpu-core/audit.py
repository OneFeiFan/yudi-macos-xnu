#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline, read-only CPU audit for yudi. No module insertion or device access."""
import argparse
import hashlib
import json
import re
import struct
import subprocess
import runpy
import tarfile
from tempfile import TemporaryDirectory
from pathlib import Path

HERE = Path(__file__).resolve().parent
KO = '16f98f36f87b0407d721079d6d6ea820c9df7877d272cd140a2278e87def4b3e'
K27 = 'f9d26eb3445ab0731a8228fe2fc02f4ce820f75875e5581c1196ea361355691c'
CPU_OBJ = 'dbb6b378ac6f2c1a09e167679629182678c271c25ac6ca1c842db91324776c74'
CPU_EXEC = 'd45b3008869c0204a8fac2fbbec1b67fba88f429044171509db071daab051545'
FKI = ('bind_cpu cpu_mpidr num_cpus kick_cpu idle_until yield thread_start '
       'thread_should_stop thread_stop thread_wait thread_wake counter counter_frequency').split()


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for block in iter(lambda: src.read(262144), b''):
            h.update(block)
    return h.hexdigest()


def plan(log, cpus, first):
    """Use the SoC's own boot records as input, never synthesize missing cores."""
    names = re.findall(r'(?:Booting Linux on physical CPU|CPU([0-9]+): Booted secondary processor)'
                       r' (0x[0-9a-fA-F]+)\b', log)
    ids = {int(cpu or 0):int(value,16) for cpu,value in names}
    check(len(names)==8 and set(ids)==set(range(8)), 'need a single complete yudi CPU boot record')
    check(1 <= cpus <= 8 and 0 <= first <= 8-cpus, 'request would be rejected or silently truncated')
    physical = [ids[first+i] & 0xffff for i in range(cpus)]
    slots = [(v & 15) | ((v >> 4) & 0xf0) for v in physical]
    check(len(set(slots))==cpus, 'duplicate Linux64 MPIDR slots')
    host = 0 if first else min(7,cpus)
    return dict(cpus=cpus,cpu_first=first,park_secondaries=0,
                linux=list(range(first,first+cpus)),mpidr=physical,slots=slots,
                default_monitor=host,host_only=sorted(set(ids)-set(range(first,first+cpus))))


def observed(log, config):
    """Require both XNU and host events; thread creation alone is insufficient."""
    n = config['cpus']
    def numbers(pattern):
        return [int(v,0) for v in re.findall(pattern,log)]
    check(numbers(r'fki: xnu: XNU CPUs (0x[0-9a-f]+)\b')==[n], 'wrong or mixed XNU count')
    check(numbers(r'fki: xnu: running on MPIDR Aff1:Aff0 (0x[0-9a-f]+)\b')==config['mpidr'][:1],
          'wrong boot CPU')
    check(not re.search(r'Kernel boot args:.*\b(?:cpus|cpumask)=',log), 'unexpected guest CPU override')
    check(not re.search(r'fki: xnu: (?:secondary CPU parked|cannot make a thread for CPU|'
                        r'XNU asked to start a CPU|kernel without linux64_cpu_entry|no distinct MPIDR|'
                        r'linux64_cpu_entry returned|CPU did not leave XNU|cannot bind to XNU)',log),
          'XNU reported startup, mapping or exit error')
    # Despite the log label, cpu_fn prints guest index c, not lcpu(c).
    starts = numbers(r'fki: xnu: XNU CPU starts on Linux CPU (0x[0-9a-f]+)\b')
    check(sorted(starts)==list(range(1,n)), 'secondary CPU launch incomplete')
    # XnuCPU logs with %#x, whose zero case need not have a 0x prefix.
    check(not re.search(r'XnuCPU: CPU .* registration failed',log), 'CPU registration failure')
    cpus = re.findall(r'XnuCPU: CPU (\d+) \(MPIDR (0x[0-9a-f]+|0)\) registered(, boot CPU)?',log)
    actual = sorted((int(i),int(m,16),bool(boot)) for i,m,boot in cpus)
    check(actual==[(i,m,i==0) for i,m in enumerate(config['mpidr'])], 'XnuCPU registration mismatch')
    psets = re.findall(r'\[processor_init\] processor (\d+) belongs to processor set (\d+) of type (\d+)',log)
    check(sorted((int(i),s,t) for i,s,t in psets)==[(i,'0','1') for i in range(n)],
          'processor set missing or different from the current single-class guest')
    return dict(registered=len(actual),secondaries=len(starts),processor_sets=1)


def module(kit,linux,ko):
    check(digest(ko)==KO, 'unreviewed xnu.ko')
    raw = ko.read_bytes()
    for k in ('cpus','cpu_first','park_secondaries','monitor_cpu'):
        check(b'parmtype='+k.encode()+b':int\0' in raw, 'missing parameter '+k)
    sizes = {k:int(v,16) for v,k in re.findall(r'^\w+ (\w+) [bB] (\w+)$',
             subprocess.check_output(['aarch64-linux-gnu-nm','-S',ko],text=True),re.M)}
    for k,n in dict(cpu_running=16*4,cpu_start_arg=16*8,cpu_thread=16*8,cpu_mpidr=16*8,
                    worlds=16*472,linux_cpu_of_slot=256,xnu_worlds=256*8).items():
        check(sizes.get(k)==n,'unexpected xnu.ko array '+k)
    for name, packaged in (('.config','kernel.config'),('Module.symvers','Module.symvers')):
        check(digest(linux/name)==digest(kit/packaged),'different FKI build '+name)
    conf = (linux/'.config').read_text().splitlines()
    for line in ('SMP=y','MODVERSIONS=y','PREEMPT=y','NR_CPUS=32'):
        check('CONFIG_'+line in conf,'unsupported Linux config '+line)
    # The pinned ELF64 embeds each version as one word followed by a fixed-width name.
    crcs = {}
    for line in (kit/'Module.symvers').read_text().splitlines():
        fields = line.split()
        if fields[1].startswith('fki_') and fields[2]=='vmlinux':
            crcs[fields[1]] = int(fields[0],16)
    for key in FKI:
        name = 'fki_'+key
        check(name in crcs and struct.pack('<Q',crcs[name])+name.encode()+b'\0' in raw,
              'missing or mismatched FKI CPU import '+name)
    spans = adjacent((linux/'System.map').read_text())
    for name, size in dict(fki_idle_task=256,fki_kick_claimed=128,fki_alt_stack=256).items():
        check(spans[name][1]==size,'unexpected FKI CPU storage '+name)
    return dict(module=KO,fki_imports=len(FKI),nr_cpus=32,worlds=16,
                symvers=digest(kit/'Module.symvers'),system_map=digest(linux/'System.map'))


def adjacent(symbols):
    pairs = [(int(a,16),k) for a,k in re.findall(r'^([0-9a-f]{16}) \w (\S+)$',symbols,re.M)]
    return {k:(a,b-a) for (a,k),(b,_) in zip(pairs,pairs[1:])}


def layout(file,offset=0):
    file.seek(offset)
    head = file.read(32)
    magic,cpu,_,_,n,sz = struct.unpack_from('<6I',head)
    check((magic,cpu)==(0xfeedfacf,0x100000c) and sz<0x100000,'not a supported arm64 Mach-O')
    buf = file.read(sz)
    at = 0
    code,driver = None,None
    for _ in range(n):
        cmd,length = struct.unpack_from('<II',buf,at)
        check(8<=length<=len(buf)-at,'bad Mach-O command')
        if cmd==0x19 and buf[at+8:at+24].rstrip(b'\0')==b'__TEXT_EXEC':
            base,_,pos,size = struct.unpack_from('<4Q',buf,at+24)
            code = (base,pos,size)
        if cmd==0x80000035:
            pos,key = struct.unpack_from('<QI',buf,at+16)
            if buf[at+key:at+length].rstrip(b'\0')==b'org.xnulinux.driver.XnuCPU':
                check(driver is None,'duplicate CPU driver')
                driver = pos
        at += length
    check(code and at==len(buf),'missing executable segment')
    return code,driver


def read_text(file,code,addr,size):
    base,pos,limit = code
    check(base<=addr and addr+size<=base+limit and 0<size<=65536,'CPU routine outside text')
    file.seek(pos+addr-base)
    data = file.read(size)
    check(len(data)==size,'short CPU routine')
    return data


def guest(kit,kc):
    km = kit/'kernel-k27.macho'
    xc = kit/'out/x12377/native-kexts/XnuCPU/XnuCPU.o'
    check(digest(km)==K27 and digest(xc)==CPU_OBJ,'review changed guest kernel or driver')
    spans = adjacent(subprocess.check_output(['llvm-nm-21','-n',km],text=True))
    for name,size in dict(_topology_cpu_array=8*128,_topology_cluster_array=2*80,
                          _linux64_ipi_pending=256*4,_linux64_vint=256*4,
                          _linux64_el0_stat=8*2*5*8).items():
        check(spans[name][1]==size,'unexpected topology or IRQ array '+name)
    hashes = {}
    with km.open('rb') as source,kc.open('rb') as final:
        base,_ = layout(source)
        code,offset = layout(final)
        check(offset is not None,'missing XnuCPU')
        driver,_ = layout(final,offset)
        check(hashlib.sha256(read_text(final,driver,driver[0],driver[2])).hexdigest()==CPU_EXEC,
              'different linked XnuCPU')
        for name in ('_ml_parse_cpu_topology','_ml_get_cpu_number','_ml_get_cluster_number',
                     '_linux64_cpu_entry','_linux64_ipi_take','_linux64_spin_relax','_linux64_cpu_signal'):
            original = read_text(source,base,*spans[name])
            check(original==read_text(final,code,*spans[name]),'KC differs at '+name)
            hashes[name] = hashlib.sha256(original).hexdigest()
            if name=='_ml_parse_cpu_topology':
                # Pinned build: w8=8 -> cpu_boot_arg on stack, index stride 1<<7 bytes.
                check(struct.unpack_from('<II',original,0x34)==(0x52800108,0xb9002fe8) and
                      struct.unpack_from('<I',original,0x1b0)[0]==0x8b081d37,'different CPU parser')
    return dict(kernel=K27,driver_object=CPU_OBJ,driver_text=CPU_EXEC,kc=digest(kc),
                text=hashes,guest_limit=8,irq_slots=256)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode',choices=('plan','registered'))
    parser.add_argument('kernel_log',type=Path)
    parser.add_argument('cpus',type=int)
    parser.add_argument('first',type=int)
    parser.add_argument('--image',type=Path,nargs=3,metavar=('INSTALLER','KC','LINUX_BUILD'))
    parser.add_argument('--prepared',type=Path,help='full REC kit directory (default: alongside installer)')
    args = parser.parse_args()
    check(args.image or not args.prepared,'--prepared requires --image')
    log = args.kernel_log.read_text(errors='replace')
    config = plan(log,args.cpus,args.first)
    result = dict(mode=args.mode, requested=config)
    if args.mode=='registered':
        result['evidence'] = observed(log,config)
    if args.image:
        installer,kc,linux = args.image
        prepared = args.prepared or installer.parent/'prepared'
        out = HERE.parents[2]/'out/rec-cpu-core/staged'
        out.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=out) as tmp:
            work = Path(tmp)
            packed = runpy.run_path(str(HERE/'staged.py'))['read'](prepared,work,config,digest)
            wlan = installer/'rec-wlan'
            receipt = json.loads((wlan/'route-host.json').read_text())
            check(packed['module']==receipt['files']['xnu.ko']==receipt['module']['module']==digest(wlan/'xnu.ko'),
                  'staged module differs from rec-wlan overlay')
            check(packed['kc']==digest(kc),'staged KC differs from requested guest')
            result['staged'] = packed
            result['host'] = module(installer/'modules',linux,work/'xnu.ko')
            result['guest'] = guest(installer/'kernel',work/'kc.bin')
    print(json.dumps(result,indent=2,sort_keys=True))


if __name__=='__main__':
    try:
        main()
    except (ValueError,KeyError,OSError,struct.error,tarfile.TarError,subprocess.CalledProcessError) as exc:
        raise SystemExit('cpu audit refused: '+str(exc))
