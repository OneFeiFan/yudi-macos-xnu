#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Private miniature ELF fixtures. Never advise a real kit, user file or guest disk."""
import json
from hashlib import sha256
import os
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'tools/boot-menu/memory'
AN = runpy.run_path(str(SRC/'analysis.py'))
OUT = ROOT/'out/rec-mem-account'
DIGEST = '26dfee96b281e8ff9886947b6cea00989584f51255e2e18048df793430db4793'
HEADER = struct.pack('<16sHHIQQQIHHHHHH', b'\x7fELF\x02\x01\x01', 3, 183, 1, 0, 64,
                     270731152, 0, 64, 56, 8, 64, 36, 35)
HEADER += struct.pack('<IIQQQQQQ', 1, 5, 0, 0, 0, 27185888, 27185888, 65536) + bytes(7*56)
HEADER += struct.pack('<III4s', 4, 20, 3, b'GNU') + bytes.fromhex('0ae2fa19fe5c0029b1587059bdbaee25fec8169f')

# The test executable still calls real mincore and posix_fadvise, but only
# through this wrapper, only on this sparse test inode and aligned span.
WRAP = r"""
#include <assert.h>
#include <stdlib.h>
int __real_posix_fadvise(int, off_t, off_t, int);
int __wrap_posix_fadvise(int fd,off_t start,off_t len,int kind)
{
    struct stat s;
    static unsigned attempts;
    assert(!fstat(fd,&s) && s.st_ino==strtoull(getenv("FIXTURE"),NULL,10));
    assert(++attempts==1 && kind==POSIX_FADV_DONTNEED);
    long page=sysconf(_SC_PAGESIZE);
    assert(start%page==0 && len>0 && len%page==0);
    assert(start>=27185986 && start-page<27185986);
    assert(start+len<=261203674 && start+len+page>261203674);
    assert((fcntl(fd,F_GETFL)&O_ACCMODE)==O_RDONLY);
    if (getenv("ADVICE_FAIL")) return EIO;
    return __real_posix_fadvise(fd,start,len,kind);
}
"""


def fake_source(root):
    body = (SRC/'account.c').read_text()
    # All substitutions below apply only to a private test executable. Its
    # one permitted release tree and fake proc files live under TMPDIR.
    for before, after in (
        ('"/data/adb/yudi-macos/releases/kit-"', json.dumps(str(root/'kit-'))),
        ('"/sys/module/xnu"', '"loaded"'), ('"/proc/meminfo"', '"meminfo"'),
        ('st.st_uid ||', 'st.st_uid!=getuid() ||'),
        ('!folder.st_uid &&', 'folder.st_uid==getuid() &&'),
        ('out->st_uid ||', 'out->st_uid!=getuid() ||'),
        ('geteuid()!=0', 'geteuid()!=getuid()'),
        ('(fs.f_type!=EXT4_SUPER_MAGIC && fs.f_type!=F2FS_SUPER_MAGIC)', 'getenv("UNSUPPORTED_FS")')
    ):
        assert body.count(before)==1
        body=body.replace(before,after)
    assert '"/data/' not in body and '"/sys/' not in body
    return body + WRAP


class Account(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OUT.mkdir(parents=True, exist_ok=True)
        tmp=tempfile.TemporaryDirectory(dir=OUT)
        cls.addClassCleanup(tmp.cleanup)
        cls.work=Path(tmp.name)
        cls.release=cls.work/'kit-0123456789abcdef'
        cls.release.mkdir(mode=0o700)
        for name in ('bin','lib','firmware'):
            (cls.release/name).mkdir(mode=0o700)
        cls.exe=cls.release/'bin/yudi-rec-mem'
        cls.env=dict(os.environ,TMPDIR=tmp.name)
        subprocess.run(['nice','-n','15','gcc','-std=gnu11','-Werror','-Wall','-Wextra','-Os','-x','c','-',
                        '-Wl,--wrap=posix_fadvise','-o',cls.exe], input=fake_source(cls.work), text=True,
                       env=cls.env, check=True, timeout=30)
        cls.dso=cls.release/'lib/libxnu_m2v.so'
        cls.manifest=cls.release/'sha256.installed'
        (cls.release/'firmware/kc.bin').write_bytes(b'fixture')
        (cls.work/'meminfo').write_text(
            'MemTotal: 15881200 kB\nMemFree: 10627752 kB\nMemAvailable: 14999999 kB\n'
            'Cached: 3000000 kB\nShmem: 700000 kB\nBuffers: 50 kB\nAnonPages: 1400000 kB\n'
            'Slab: 300000 kB\nSReclaimable: 100000 kB\nKernelStack: 20000 kB\n'
            'PageTables: 30000 kB\nPercpu: 8000 kB\nActive(file): 1000000 kB\n')

    def setUp(self):
        self.dso.unlink(missing_ok=True)
        (self.work/'loaded').unlink(missing_ok=True)
        self.manifest.write_text(DIGEST+'  lib/libxnu_m2v.so\n')
        # Only 3 populated pages, no renderer bytes from any actual artifact.
        with self.dso.open('wb') as f:
            f.write(HEADER)
            f.seek(40<<20)
            f.write(b'x'*4096)
            f.seek(252<<20)
            f.write(b'y'*4096)
            f.truncate(270733456)
            f.flush()
            os.fsync(f.fileno())
        self.env['FIXTURE']=str(self.dso.stat().st_ino)

    def call(self,*args,**env):
        p=subprocess.run([self.exe,*args], cwd=self.work, text=True, capture_output=True, timeout=6,
                         env=dict(self.env,**env),check=True)
        self.assertNotIn(str(self.release),p.stdout+p.stderr)
        self.assertNotIn('libxnu',p.stdout+p.stderr)
        self.assertEqual(len(p.stdout.splitlines()),1)
        return p.stdout

    def test_scoped_advice(self):
        before=self.dso.stat()
        self.assertLess(before.st_blocks*512,2<<20)
        row=AN['sample'](self.call('launch',self.release,'--release-tail'))
        self.assertEqual(row['advice'],'advised')
        self.assertEqual(row['rc'],0)
        self.assertGreater(row['debug_kib'],0)
        self.assertGreaterEqual(row['after_debug_kib'],0)
        after=self.dso.stat()
        self.assertEqual((before.st_size,before.st_ino,before.st_mtime_ns),
                         (after.st_size,after.st_ino,after.st_mtime_ns))
        info=AN['sample'](self.call('budget',self.release))
        self.assertGreaterEqual(row['m2v_kib']-row['debug_kib'],2*os.sysconf('SC_PAGESIZE')//1024)
        self.assertGreaterEqual(info['m2v_kib']-info['debug_kib'],row['m2v_kib']-row['debug_kib'])
        self.assertEqual(info['advice'],'off')
        self.assertEqual(row['concurrent_free_delta_kib'],0) # frozen synthetic /proc/meminfo
        with self.dso.open('rb') as f:
            self.assertEqual(f.read(len(HEADER)),HEADER)
            for offset, data in ((40,b'x'),(252,b'y')):
                f.seek(offset<<20)
                self.assertEqual(f.read(4096),data*4096)
        print('synthetic resident debug KiB',row['debug_kib'],'->',row['after_debug_kib'],
              'other KiB',info['m2v_kib']-info['debug_kib'],'unchanged data, one advisory syscall')

    def test_opt_in_and_failure(self):
        self.assertEqual(AN['sample'](self.call('launch',self.release))['advice'],'off')
        row=AN['sample'](self.call('launch',self.release,'--release-tail',ADVICE_FAIL='1'))
        self.assertEqual((row['advice'],row['rc']),('error',5))
        for stage in AN['STAGES']:
            if stage=='launch':
                continue
            hit=subprocess.run([self.exe,stage,self.release,'--release-tail'], cwd=self.work,
                               env=self.env, capture_output=True, timeout=4)
            self.assertEqual((hit.returncode,hit.stdout),(2,b''))

    def test_reject_unpaired(self):
        def refuse(**env):
            row=AN['sample'](self.call('launch',self.release,'--release-tail',**env))
            self.assertEqual((row['advice'],row['after_debug_kib']),('unpaired',None))
        refuse(UNSUPPORTED_FS='1')
        (self.work/'loaded').touch()
        refuse()
        (self.work/'loaded').unlink()
        self.dso.chmod(0o666)
        refuse()
        self.dso.chmod(0o600)
        original=self.dso.with_suffix('.other')
        self.dso.rename(original)
        self.dso.symlink_to(original)
        refuse()
        self.dso.unlink()
        self.dso.hardlink_to(original)
        refuse()
        original.unlink()
        with self.dso.open('r+b') as f:
            f.seek(64+32)
            f.write(struct.pack('<Q',27185987))
        refuse()
        with self.dso.open('r+b') as f:
            f.write(HEADER)
        self.manifest.write_text('0'*64+'  lib/libxnu_m2v.so\n')
        refuse()

    def test_accounting_no_double_count(self):
        early=self.call('launch',self.release)
        late=self.call('budget',self.release).replace('MemFree=10627752','MemFree=10627800')
        record=AN['report'](early+late)
        a,b=record['stages']
        self.assertEqual(a['nonfree_kib'],5253448)
        self.assertEqual(a['file_cache_estimate_kib'],2300000)
        self.assertEqual(a['residual_estimate_kib'],495398)
        self.assertEqual(b['delta_MemFree'],48)
        self.assertIsNone(a['Dirty'])
        raw='FKI_BUDGET total_kb=15881200 free_kb=10627752 host_guard_mb=1984 ram_min_mb=3072 ram_mb=7872\n'
        self.assertEqual(AN['report'](raw)['stages'],[])
        for log in (early+early,late+early,raw+raw,late.replace('MemFree=10627800','MemFree=-1'),
                    early.rstrip()+' Cached=12\n',late.replace('advice=off','advice=advised')):
            with self.assertRaises(ValueError):
                AN['report'](log)

    def test_split_startup(self):
        main=self.work/'one.memory.log'
        boot=self.work/'one.boot.log'
        row=self.call('launch',self.release)
        import re
        def at(stage):
            return re.sub(r'boot_ms=\d+', 'boot_ms='+str(1000+AN['STAGES'].index(stage)),
                          row.replace('stage=launch','stage='+stage))
        main.write_text(''.join(map(at, ('launch','wifi','host','owned'))))
        boot.write_text(at('budget')+'FKI_BUDGET total_kb=15881200 free_kb=10627808 host_guard_mb=1984 '
                        'ram_min_mb=3072 ram_mb=7872\n'+at('prepared')+'BOOT_INSMOD disk=do-not-export\n')
        report=AN['joined'](main,boot)
        self.assertEqual([s['stage'] for s in report['stages']],
                         ['launch','wifi','host','budget','prepared','owned'])
        self.assertEqual(report['budget']['free_kib'],10627808)
        self.assertNotIn('do-not-export',json.dumps(report))
        with self.assertRaises(ValueError):
            AN['joined'](main,self.work/'two.boot.log')
        boot.write_text(boot.read_text().replace(at('prepared'),''))
        self.assertEqual(AN['joined'](main,boot)['missing_stages'],['prepared'])
        boot.write_text(boot.read_text()+at('host'))
        with self.assertRaises(ValueError):
            AN['joined'](main,boot)

    def test_arm_when_available(self):
        qemu=os.environ.get('REC_ACCOUNT_QEMU')
        artifact=os.environ.get('REC_ACCOUNT_BUILD')
        if not qemu or not artifact:
            self.skipTest('optional offline arm64 replay requires REC_ACCOUNT_QEMU and REC_ACCOUNT_BUILD')
        exe=Path(artifact)/'yudi-rec-mem'
        receipt=json.loads((exe.parent/'memory.json').read_text())
        self.assertEqual(sha256(exe.read_bytes()).hexdigest(),receipt['sha256'])
        self.assertEqual(receipt['renderer_sha256'],DIGEST)
        for name,expected in receipt['inputs'].items():
            self.assertEqual(sha256((ROOT/name).read_bytes()).hexdigest(),expected)
        # No release argument, no advice. Aggregate readings only.
        hit=subprocess.run([qemu,exe,'budget'],check=True,capture_output=True,text=True,timeout=10)
        row=AN['sample'](hit.stdout)
        self.assertEqual((row['advice'],row['debug_kib']),('off',None))
        print('AArch64 aggregate line parsed, executable and receipt verified')


if __name__=='__main__':
    unittest.main()
