# SPDX-License-Identifier: MIT
"""Synthetic REC exits only. No real process access or device operations."""
from pathlib import Path
import os
import runpy
import shutil
import subprocess as sp
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
D = ROOT/'tools/boot-menu/cpu-core'
API = runpy.run_path(str(D/'exit.py'))
sample, classify = API['sample'], API['classify']
BOOT = '11111111-1111-2222-3333-444444444444'
SESSION = BOOT+'-123'
SHA = 'a'*64
RELEASE = 'kit-'+SHA[:16]
TAG = 'zero-diag-recovery-'+SESSION
READY = f'format=YUDI_REC1\nlauncher_sha256={SHA}\nsession={SESSION}\n'
DONE = READY+'step=return\nstatus=returned\nreason=none'
STOP = ('12.00 540.00\nREC_HALT_REQUESTED\n'+DONE+
        '\n15.00 570.00\nYUDI_GUEST_HALTED\nYUDI_RECOVERY_RETURN status=0\n')


def put(root,name,body):
    p = root/name
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(str(body)+'\n')


def fixture(root,n,live):
    r = root/'data/adb/yudi-native'
    put(r,'.recovery-result',READY+'step=monitor\nstatus=presented\nreason=none' if live else DONE)
    put(r,'active.conf',f'revision={RELEASE}\nlauncher_sha256={SHA}')
    put(r,'releases/'+RELEASE+'/WORK-DISK','/data/local/work.img')
    put(root,'proc/sys/kernel/random/boot_id',BOOT)
    put(root,'proc/uptime','10.00 210.00' if live else '16.00 220.00')
    put(root,'proc/meminfo','MemAvailable: 2400 kB\nMemFree: 1800 kB')
    put(root,'proc/1/stat','1 (init) S 0')
    put(root,'sys/module/firmware_class/parameters/path',
        '/data/adb/yudi-native/releases/'+RELEASE+'/firmware' if live else '')
    if live:
        for name in API['MODULES']:
            put(root,'sys/module/'+name+'/initstate','coming' if name=='xnu' else 'live')
            put(root,'sys/module/'+name+'/refcnt','1')
        x = root/'sys/module/xnu/parameters'
        for k,v in dict(cpus=n,cpu_first=8-n,park_secondaries=0).items():
            put(x,k,v)
        put(x,'fki_loan_status','enabled=1 stopped=0 pages=1 owner=1 wait_mask=6 failed=0 grants=3 returned=2')
        for i in range(1,n):
            put(root,f'proc/{400+i}/stat',f'{400+i} (xnu-cpu) S 2')
        put(root,'proc/123/stat','123 (sh) S 1')
    prefix = 'data/local/work.img.yudi/visible-ab/'+TAG
    put(root,prefix+'.boot-id',BOOT)
    rows = ['YUDI_STARTUP_CAPTURE_READY '+TAG+'0','fki: xnu: guest halted, run ended',
            'YUDI_STARTUP_CAPTURE_READY '+TAG,'fki: xnu: FKI owned 0x80000000',
            'fki: xnu: XNU CPUs '+hex(n)]
    rows += ['fki: xnu: XNU CPU starts on Linux CPU '+hex(i) for i in reversed(range(1,n))]
    worker = [f'uptime=3.20 event=supervisor_start pid=19 boot_id={BOOT}',
              'uptime=3.30 event=worker_start pid=20 starttime=330']
    for pid,role in enumerate(('insmod','host','bridge','watch','pool','kernel'),20):
        put(root,prefix+'.'+role+'.pid',pid)
        put(root,prefix+'.'+role+'.starttime',330)
        if live:
            put(root,f'proc/{pid}/stat',f'{pid} (comm) S 1 '+'0 '*17+'330')
    if not live:
        rows += ['fki: xnu: guest halted, run ended',
                 'fki: xnu: run ended by stage hook, r = 0x0000000000000001']
        worker += ['uptime=13.40 event=worker_exit pid=20 exit_code=0',
                   'uptime=13.41 event=supervisor_exit exit_code=0']
    put(root,prefix+'.kernel.log','\n'.join(rows))
    put(root,prefix+'.insmod.status','\n'.join(worker))


class Exit(unittest.TestCase):
    def setUp(self):
        out = ROOT/'out/rec-cpu-exit'
        out.mkdir(parents=True,exist_ok=True)
        tmp = TemporaryDirectory(dir=out)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def capture(self,dst,bb=False,ok=True):
        env = os.environ.copy()
        sh = ['sh']
        if bb:
            busybox = shutil.which('busybox')
            if not busybox:
                self.skipTest('no BusyBox')
            sh = [busybox,'sh']
            tools = self.root/'bin'
            tools.mkdir(exist_ok=True)
            for cmd in ('cat','awk','grep'):
                if not (tools/cmd).exists():
                    (tools/cmd).symlink_to(busybox)
            env['PATH'] = str(tools)
        r = sp.run([*sh,D/'read-exit.sh','--fixture',dst],env=env,capture_output=True,text=True,timeout=5)
        self.assertEqual(r.returncode,0 if ok else 2,r.stdout+r.stderr)
        return r.stdout+r.stderr

    def pair(self,n=8,bb=False):
        for who in ('before','after'):
            fixture(self.root/who,n,who=='before')
        return self.capture(self.root/'before',bb),self.capture(self.root/'after',bb)

    def test_4_and_8(self):
        for n in (4,8):
            b,a = map(sample,self.pair(n,bb=n==8))
            self.assertEqual(classify(b)['state'],'guest_present')
            self.assertEqual(classify(a)['state'],'missing_baseline')
            self.assertEqual(classify(b,a)['state'],'exit_complete')
            self.assertEqual(API['stop_record'](STOP,b,a),[12000,15000])
            self.assertEqual(classify(b,a)['delta_kib']['MemFree'],0)

    def test_stale_or_faulted(self):
        b,a = self.pair()
        for header in ('XNU took a fault it cannot handle','CPU did not leave XNU in 5 s: 0x7',
                       'guest requested restart, run ended','linux64_cpu_entry returned'):
            updated = a.replace('KERNEL guest halted, run ended','KERNEL '+header)
            self.assertEqual(classify(sample(b),sample(updated))['state'],'fault')
        missing = a.replace('KERNEL guest halted, run ended\n','')
        self.assertEqual(classify(sample(b),sample(missing))['state'],'halt_unconfirmed')
        missing = a.replace('KERNEL run ended by stage hook, r = 0x0000000000000001\n','')
        self.assertEqual(classify(sample(b),sample(missing))['state'],'incomplete')

    def test_half_exit_and_loans(self):
        b,a = self.pair()
        for key,repl,expected in (
                ('KTHREADS 0','KTHREADS 1','partial_exit'),
                ('MODULE xnu absent -','MODULE xnu live 1','residual'),
                ('MODULE yudi_gpu absent -','MODULE yudi_gpu live 0','residual'),
                ('MODULE yudi_dma16 absent -','MODULE yudi_dma16 live 0','residual'),
                ('bridge absent','bridge present','residual'),
                ('FIRMWARE detached','FIRMWARE selected','residual'),
                ('REC_EXIT_END','LOAN enabled=1 stopped=1 pages=1 owner=0 wait_mask=2 failed=0\nREC_EXIT_END','residual'),
                ('status=returned','status=running','incomplete')):
            got = classify(sample(b),sample(a.replace(key,repl)))
            self.assertEqual(got['state'],expected)
            self.assertEqual(got['restart'],'blocked')

    def test_native_module_required(self):
        b,a = self.pair()
        with self.assertRaises(ValueError):
            sample(a.replace('MODULE yudi_gpu absent -\n',''))
        for live in (b.replace('MODULE yudi_gpu live 1','MODULE yudi_gpu absent -'),
                     b.replace('FIRMWARE selected','FIRMWARE residual')):
            self.assertEqual(classify(sample(live),sample(a))['state'],'missing_baseline')

    def test_old_and_current_firmware_still_attached(self):
        b,_ = self.pair()
        for directory in ('yudi-native/releases/'+RELEASE, 'yudi-native/releases/kit-other',
                          'yudi-macos/releases/'+RELEASE):
            put(self.root/'after','sys/module/firmware_class/parameters/path',
                '/data/adb/'+directory+'/firmware')
            result = classify(sample(b),sample(self.capture(self.root/'after')))
            self.assertEqual(result['state'],'residual',directory)
            self.assertEqual(result['restart'],'blocked')

    def test_missing_reboot_changed_worker_or_receipt(self):
        b,a = self.pair()
        for body in (a.replace('REC_EXIT_END',''),a.replace('worker_start pid=20','worker_start pid=99'),
                     a.replace(BOOT,'2'*8+BOOT[8:]),a.replace('uptime=16.00','uptime=1.00'),
                     a.replace('KERNEL XNU CPU starts on Linux CPU 0x6','KERNEL XNU CPU starts on Linux CPU 0x5')):
            with self.assertRaises(ValueError):
                classify(sample(b),sample(body))
        put(self.root/'after','proc/sys/kernel/random/boot_id','2'*8+BOOT[8:])
        self.assertIn('reason=stale',self.capture(self.root/'after',ok=False))
        for body in (STOP.replace(BOOT,'2'*8+BOOT[8:]),STOP.replace('status=0','status=1')):
            with self.assertRaises(ValueError):
                API['stop_record'](body,sample(b),sample(a))

    def test_history_or_residency_alone_never_grant_restart(self):
        b = ('MemFree: 400 kB\nMemAvailable: 500 kB\nMemTotal: 1000 kB\nCached: 70 kB\nAnonPages: 20 kB\n'
             'REC_FILE_CACHE boot_ms=10000 page_bytes=4096 size_bytes=8192 resident_kib=4 changed=0\n')
        a = b.replace('10000','15500').replace('resident_kib=4','resident_kib=8')
        self.assertEqual(API['residency'](b,a,[12000,15000])['by_size_delta_kib'][8192],4)
        with self.assertRaises(ValueError):
            API['residency'](b,a.replace('changed=0','changed=1'),[12000,15000])
        self.assertEqual(API['historical']('YUDI_GUEST_HALTED\nxnu: guest halted, run ended')['restart'],'blocked')


if __name__=='__main__':
    unittest.main()
