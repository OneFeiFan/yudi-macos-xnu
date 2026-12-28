# SPDX-License-Identifier: MIT
"""Same 7936 MiB aggregate, different exits. Compare control vs. instrumented C."""
import runpy
import shutil
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TRACE = runpy.run_path(str(ROOT/'tools/boot-menu/memory/trace-alloc.py'))

DRIVER = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#define pr_info(...) fprintf(stderr, __VA_ARGS__)
typedef uint64_t fki_u64;
struct fki_region { void *va; fki_u64 pa, size; void *handle; };
static uint64_t yudi_host_free_bytes(void);
static int fki_contig_alloc(uint64_t, struct fki_region *);
static void fki_contig_free(struct fki_region *);
#include "fki_extents.h"
#define M YUDI_MIB
static int scenario, issued, released, samples, active[65];
static uint64_t remaining = 12605228ULL * 1024;
static uint64_t base = 12288ULL * M;

static uint64_t yudi_host_free_bytes(void) {
    samples++;
    if (issued == 16 && samples > 33) {
        if (scenario == 3) return 1984 * M;
        if (scenario == 4) return 2020 * M;
    }
    if (issued == 16 && scenario == 5) return 1800 * M;
    return remaining;
}
static int fki_contig_alloc(uint64_t size, struct fki_region *p) {
    printf("request %llu\n", (unsigned long long)(size/M));
    if (scenario && issued == 15 && size == 512*M) return -ENOMEM;
    if (scenario == 1 && issued == 16) return -ENOMEM;
    if (scenario == 2 && issued == 16 && size == 256*M) return -ENOMEM;
    if (scenario == 6 && issued == 16) return -EIO;
    if (scenario == 9 && issued && size > 64*M) return -ENOMEM;
    if (scenario == 8 && size > 64*M) return -ENOMEM;
    if (scenario == 7 && issued == 16) base -= 3072*M;
    if (scenario == 9 && issued) base += issued == 1 ? 512*M : size;
    else base -= size;
    if (scenario == 10 && issued == 16) base++;
    ++issued;
    assert(issued <= 64);
    active[issued] = 1;
    remaining -= size;
    *p=(struct fki_region){&active[issued],base,size,(void*)(uintptr_t)(issued*8)};
    return 0;
}
static void fki_contig_free(struct fki_region *p) {
    assert(*(int*)p->va == 1);
    *(int*)p->va = 0;
    remaining += p->size;
    ++released;
    printf("free %d\n", (int)((uintptr_t)p->handle/8));
}
int main(int argc, char **argv) {
    assert(argc == 2);
    scenario=atoi(argv[1]);
    struct yudi_ram ram={0};
    int rc=yudi_ram_alloc(&ram,94846976,3072*M,9920*M,1984*M);
    printf("rc=%d n=%u held=%llu span=%llu samples=%d\n",rc,ram.nr,
           (unsigned long long)(ram.owned/M),(unsigned long long)(ram.span/M),samples);
    yudi_ram_release(&ram);
    assert(!ram.nr && released == issued && remaining == 12605228ULL * 1024);
    return 0;
}
'''


class Trace(unittest.TestCase):
    def test_allocations(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            header = TRACE['HEADER']
            shutil.copyfile(header, folder/header.name)
            for name in ('control', 'trace'):
                if name == 'trace':
                    TRACE['project'](folder)
                sp.run(['cc', '-Wall', '-Wextra', '-Werror', '-std=c11', '-x', 'c', '-',
                        '-o', name], cwd=folder, input=DRIVER, text=True, check=True)
            cases = ['goal', 'oom64', 'low_boot', 'reserve', 'below_unit',
                     'guard_after', 'allocator', 'low_boot', 'layout', 'run_limit', 'insert']
            for i, reason in enumerate(cases):
                with self.subTest(reason=reason, case=i):
                    old, new = [sp.run([folder/name, str(i)], capture_output=True, text=True,
                                       check=True) for name in ('control', 'trace')]
                    self.assertEqual(old.stdout, new.stdout)
                    self.assertEqual(old.stderr, '')
                    self.assertEqual(new.stderr.count('\n'), 1)
                    self.assertIn(f'YUDI_FKI_END1 stop={reason} ', new.stderr)
                    if i in (1, 2, 3, 4, 7):
                        self.assertIn('rc=0 n=16 held=7936 span=7936', new.stdout)
                    if i == 0:
                        self.assertIn('rc=0 n=20 held=9984 span=9984', new.stdout)
                    if i == 1:
                        self.assertIn('s512=16/15/1 s256=2/1/1 s128=1/0/1 s64=1/0/1', new.stderr)
                    if i == 2:
                        self.assertIn('reject_kib=131072 gap_kib=0', new.stderr)
                    if i == 7:
                        self.assertIn('reject_kib=262144 gap_kib=3145728', new.stderr)
                    if i == 9:
                        self.assertIn('rc=0 n=64 held=4544', new.stdout)
                    if i in (5, 6, 8, 10):
                        self.assertIn('n=0 held=0', new.stdout)


if __name__ == '__main__':
    unittest.main()
