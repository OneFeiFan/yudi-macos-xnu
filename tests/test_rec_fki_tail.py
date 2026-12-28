# SPDX-License-Identifier: MIT
"""REC fallback using the actual generated C allocator and paired guest reader."""
from pathlib import Path
import re
import runpy
import shutil
import subprocess as sp
import tempfile
import unittest

TEST = Path(__file__).resolve()
MOD = runpy.run_path(str(TEST.parents[1]/'tools/boot-menu/memory/tail-build.py'))
FIX = runpy.run_path(str(TEST.with_name('test_rec_fki_end.py')))
PROBE = FIX['LAUNCH'].replace('12605228', '11707540').replace('9792', '8896').replace('9920', '8896')
C = FIX['FIX']['DRIVER'].split('static int scenario')[0] + r'''
static int scenario, live[80], issued, retired, tries;
static uint64_t free_b = 11707540ULL * 1024, top = 44*1024*M;
static uint64_t yudi_host_free_bytes(void) {
    if (scenario == 6 && issued == 18) return 1983*M;
    if (scenario == 7 && issued == 16 && tries) return 2000*M;
    return free_b;
}
static int fki_contig_alloc(uint64_t size, struct fki_region *p) {
    uint64_t pa;
    if (issued < 16) {
        if (issued == 15 && size == 512*M) return -ENOMEM;
        assert(size == (issued == 15 ? 256 : 512)*M);
        top -= size;
        pa = top;
    } else {
        if (size >= 64*M) return -ENOMEM;
        assert(size == 32*M || size == 16*M || size == 8*M);
        assert(++tries <= 71);
        if (scenario == 1 && size > 16*M) return -ENOMEM;
        if (scenario == 2 && size > 8*M) return -ENOMEM;
        if (scenario == 3 || scenario == 7) return -ENOMEM;
        if (scenario == 4 && issued == 19) return -ENOMEM;
        if (scenario == 5 && issued == 17) return -EIO;
        if (scenario == 8 && (tries == 2 || tries == 4)) return -ENOMEM;
        pa = (44*1024 + (issued-16)*32)*M;
        if (scenario == 9 || (scenario == 10 && issued < 19)) pa = (2048+32*(issued-16))*M;
        if (scenario == 11) pa += 4096*M;
        if (scenario == 12) pa = top;
        if (scenario == 13 && issued == 17) pa++;
        if (scenario == 14 && issued == 17) size /= 2;
        if (scenario == 15 && issued == 17) pa -= 64*M;
        if (scenario == 16) pa += 32*M;
        if (scenario == 17) {
            if (issued == 17 || issued == 18) return -ENOMEM;
            if (issued == 16) pa += 32*M;
        }
    }
    assert(++issued < 80);
    live[issued] = 1;
    free_b -= size;
    *p = (struct fki_region){&live[issued], pa, size, (void *)(uintptr_t)(issued*8)};
    return 0;
}
static void fki_contig_free(struct fki_region *p) {
    int id = (int)((uintptr_t)p->handle/8);
    assert(id >= 1 && id <= issued && live[id] == 1 && p->va == &live[id]);
    live[id] = 0;
    ++retired;
    free_b += p->size;
}
int main(int argc, char **argv) {
    struct yudi_ram r = {0};
    assert(argc == 2);
    scenario = atoi(argv[1]);
    assert(yudi_ram_alloc(&r,94846976,3072*M,8896*M,1984*M)==0);
    assert(r.nr <= 64 && r.runs[0].pa == top && r.runs[0].size == 256*M);
    assert(r.owned <= 8960*M && r.owned % (64*M) == 0 && r.nr == (unsigned)(issued-retired));
    uint64_t sum = 0;
    for (unsigned i=0;i<r.nr;i++) {
        struct fki_region *p = &r.runs[i];
        if (i<16) assert((uintptr_t)p->handle == (16-i)*8);
        assert(*(int*)p->va && yudi_ram_va(&r,p->pa,p->size) == p->va);
        assert(!yudi_ram_va(&r,p->pa+p->size-16384,32768));
        if (i) assert(r.runs[i-1].pa+r.runs[i-1].size <= p->pa);
        sum += p->size;
    }
    assert(sum == r.owned);
    for (unsigned i=0;i<r.gaps;i++) {
        assert(!yudi_ram_va(&r,r.holes[i].base,16384));
        sum += r.holes[i].size;
    }
    assert(sum == r.span);
    printf("%u %llu %llu\n",r.nr,(unsigned long long)r.owned,(unsigned long long)r.span);
    yudi_ram_release(&r);
    assert(!r.nr && !r.owned && !r.gaps && !r.span && retired == issued && free_b == 11707540ULL*1024);
    return 0;
}
'''


class Tail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.logs = []
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            shutil.copyfile(MOD['HEADER'], root/'fki_extents.h')
            MOD['project'](root)
            sp.run(['cc', '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-x', 'c', '-',
                    '-o', 'case'], cwd=root, text=True, input=C, check=True)
            for i in range(18):
                run = sp.run([root/'case', str(i)], text=True, capture_output=True)
                if run.returncode:
                    raise RuntimeError(f'case {i}: {run.stderr}')
                nr, held, span = map(int, run.stdout.split())
                rows = run.stderr.splitlines()
                assert len(rows) == 2
                cls.logs.append(FIX['MARK'] + f"""[ 120.100008] {rows[0]}
[ 120.100009] {rows[1]}
[ 120.100010] fki: xnu: FKI runs {nr:#018x}
[ 120.100011] fki: xnu: FKI owned {held:#018x}
[ 120.100012] fki: xnu: FKI span {span:#018x}
[ 195.100000] fki: darwin console: F8_RAM_BYTES {held}
[ 195.200000] fki: darwin console: F8_CPU 8
""")

    def read(self, log):
        return FIX['read'](PROBE, log, FIX['PROFILE'], FIX['SESSION'], expect_tail=True)

    def test_ownership(self):
        stops = ('goal slots slots oom8 oom8 error post_guard guard slots low goal layout '
                 'invalid invalid invalid invalid goal oom8').split()
        gains = [1024,768,384,0,64,0,0,0,384,0,1024,0,0,0,0,0,1024,0]
        for i, (stop, gain) in enumerate(zip(stops, gains, strict=True)):
            with self.subTest(case=i):
                data = self.read(self.logs[i])
                self.assertEqual(data['status'], 'paired')
                self.assertEqual(data['trace']['held_mib'], 7936)
                self.assertEqual(data['tail']['stop'], stop)
                self.assertEqual(data['tail']['added_mib'], gain)
                self.assertEqual(data['guest_mib'], 7936+gain)
                self.assertIsNone(data['verified_gain_mib'])

    def test_receipts(self):
        case = self.logs[0]
        line, = re.findall('.*YUDI_FKI_TAIL1.*\n', case)
        for old, new in [(line,''), (line,line*2), ('n32=32','n32=31'), ('low=0','low=1'),
                         ('base_nr=16','base_nr=15'), ('120.100009','120.100007'),
                         ('RAM_BYTES 9395240960','RAM_BYTES 8321499136')]:
            with self.subTest(field=old):
                self.assertIn(old, case)
                with self.assertRaises(ValueError):
                    self.read(case.replace(old, new))


if __name__ == '__main__':
    unittest.main()
