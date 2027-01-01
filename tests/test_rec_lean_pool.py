#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""A pool of 12608 MiB or more: the claim in xnu.ko and the launcher's budget."""
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import unittest
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
POOL = ROOT/'tools/boot-menu/memory/exclusive'
STUB = r'''
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef unsigned long long fki_u64;
struct fki_region { void *va; fki_u64 pa, size; void *handle; };
struct firmware { size_t size; const unsigned char *data; };
#define YUDI_MIB (1ULL << 20)
#define YUDI_UNIT (64 * YUDI_MIB)
#define YUDI_CHUNK (512 * YUDI_MIB)
#define YUDI_MAX_SPAN (16ULL << 30)
#define YUDI_MAX_RUNS 4U
struct yudi_ram { struct fki_region runs[4]; unsigned nr, gaps; fki_u64 owned, span; };
static char *tail; static fki_u64 kernel_pool, free_now = 1200 * YUDI_MIB; static int claimed;
static fki_u64 yudi_host_free_bytes(void) { return free_now; }
static fki_u64 yudi_boot_reserve(fki_u64 s) { return s / 64 > YUDI_UNIT ? s / 64 : YUDI_UNIT; }
/* Addresses only. The one part that is touched is the tail. */
static fki_u64 piece[4]; static unsigned pieces; static int old_kernel;
static int fki_fox_claim(unsigned long size, struct fki_region *r)
{
    static const fki_u64 at[] = { 0x800000000ull, 0x840000000ull, 0xb80000000ull, 0xbc0000000ull };
    if (size ? (pieces != 1 || size != kernel_pool) : old_kernel) return -ENODEV;
    if (claimed == (int)pieces) return size ? -EBUSY : -ENOENT;
    r->va = tail + 128 * YUDI_MIB - piece[claimed]; r->pa = at[claimed]; r->size = piece[claimed]; r->handle = &claimed; claimed++;
    return 0;
}
static void fki_contig_free(struct fki_region *r) { claimed--; memset(r, 0, sizeof *r); }
static void yudi_ram_release(struct yudi_ram *r) { claimed = 0; memset(r, 0, sizeof *r); }
static int yudi_ram_finish(struct yudi_ram *r, fki_u64 boot) { (void)boot; r->span = r->runs[r->nr - 1].pa + r->runs[r->nr - 1].size - r->runs[0].pa; return 0; }
static int request_firmware_into_buf(const struct firmware **f, const char *n, void *d, void *buf, size_t z)
{
    static struct firmware fw; (void)n; (void)d; assert(buf == tail && z == 128 * YUDI_MIB);
    memcpy(buf, "KC", 2); fw.data = buf; fw.size = 2; *f = &fw; return 0;
}
static void release_firmware(const struct firmware *f) { (void)f; }
#include "compact.h"
int main(void)
{
    static const unsigned mib[] = { 12608, 12672, 13056, 13696, 14336 };
    const fki_u64 boot = 94863360, guard = 512 * YUDI_MIB;
    tail = calloc(1, 128 * YUDI_MIB);
    for (unsigned i = 0; i < 5; i++) {
        struct yudi_ram r = {0}; const void *data; unsigned long len;
        kernel_pool = piece[0] = mib[i] * YUDI_MIB; pieces = 1; old_kernel = i & 1;
        /* As the launcher and the module work it out. */
        const fki_u64 ram_mb = mib[i] - 64, pool = ram_mb * YUDI_MIB + YUDI_UNIT;
        assert(!yudi_fox_stage(&r, "kc", &data, &len, guard, pool) && data == tail && len == 2 && r.owned == kernel_pool);
        assert(yudi_fox_alloc(&r, boot, 3072 * YUDI_MIB, (ram_mb - 64) * YUDI_MIB, guard) == -EINVAL); /* not all of it */
        assert(!yudi_fox_alloc(&r, boot, 3072 * YUDI_MIB, ram_mb * YUDI_MIB, guard) && r.span == kernel_pool);
        yudi_fox_unstage(&r); assert(!tail[0] && !tail[1]);
        yudi_ram_release(&r);
        /* Another size than the reservation, too small, odd, too large, no room. */
        assert(yudi_fox_stage(&r, "kc", &data, &len, guard, pool + YUDI_UNIT) < 0 && !claimed);
        assert(yudi_fox_stage(&r, "kc", &data, &len, guard, 12544 * YUDI_MIB) == -EINVAL);
        assert(yudi_fox_stage(&r, "kc", &data, &len, guard, pool + 1) == -EINVAL);
        assert(yudi_fox_stage(&r, "kc", &data, &len, guard, (16384 + 64) * YUDI_MIB) == -EINVAL);
        assert(yudi_fox_stage(&r, "kc", &data, &len, 500 * YUDI_MIB, pool) == -EINVAL);
        assert(yudi_fox_stage(&r, "kc", &data, &len, 1300 * YUDI_MIB, pool) == -ENOSPC && !r.nr && !claimed);
    }
    /* The two banks of the tablet, and what must not pass: a first piece too
     * small for the tables, one that is missing, two that overlap. */
    old_kernel = 0;
    static const struct { unsigned mib[4]; int ok; } set[] = { {{512, 13184}, 1}, {{768, 13184, 128}, 1}, {{256, 13440}, 0}, {{512, 12288}, 0}, {{13184, 512}, 0 /* overlap */} };
    for (unsigned i = 0; i < 5; i++) {
        struct yudi_ram r = {0}; const void *data; unsigned long len; fki_u64 pool = 0;
        for (pieces = 0; pieces < 4 && set[i].mib[pieces]; pieces++) pool += piece[pieces] = set[i].mib[pieces] * YUDI_MIB;
        if (i == 3) pool = 13696 * YUDI_MIB; /* one is missing */
        int rc = yudi_fox_stage(&r, "kc", &data, &len, guard, pool);
        if (!rc) rc = yudi_fox_alloc(&r, boot, 3072 * YUDI_MIB, pool - 64 * YUDI_MIB, guard);
        assert((rc == 0) == set[i].ok && (rc || (r.nr == pieces && r.owned == pool && r.span > pool)));
        if (r.nr) yudi_ram_release(&r);
        assert(!claimed && !r.nr);
    }
    puts("LEAN_POOL ok");
    return 0;
}
'''


class Pool(unittest.TestCase):
    def test_claim(self):
        with TemporaryDirectory() as d:
            d = Path(d)
            (d/'linux').mkdir()
            (d/'linux/firmware.h').write_text('')
            (d/'t.c').write_text(STUB)
            sp.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-sign-compare', '-I', d, '-I', POOL, '-o', d/'t', d/'t.c'], check=True)
            self.assertIn('LEAN_POOL ok', sp.run([d/'t'], check=True, capture_output=True, text=True).stdout)

    @unittest.skipUnless(shutil.which('mksh'), 'needs mksh')
    def test_budget(self):
        render = runpy.run_path(str(POOL/'pair.py'))['render_budget']
        def plan(pool, lean, free, cma, reclaimed=None):
            t = render(12608, '64', lean)
            with TemporaryDirectory() as d:
                (Path(d)/'mem').write_text(f'CmaFree: {cma*1024} kB\nMemAvailable: {free*1024} kB\n')
                (Path(d)/'pool').write_text(f'{pool}\n')
                t = t.replace('/sys/module/fki/parameters/exclusive_mb', d+'/pool').replace('/proc/meminfo', d+'/mem')
                # Simulate the host-only operations. Never touch a real cache or socket.
                t = t.replace('[ ! -e /sys/module/xnu ] && [ -S /tmp/yudi-recovery-live/display.sock ]', ':')
                t = t.replace('sync && echo 3 > /proc/sys/vm/drop_caches', ':')
                self.assertNotIn('/proc/sys/', t)
                after = free if reclaimed is None else reclaimed
                setup = f'check_memory=0; yudi_fki_budget() {{ free_kb={after*1024}; }}'
                r = sp.run(['mksh', '-eu', '-c', f'fail() {{ echo "FAIL $*"; exit 1; }}\nsingle=; check_host=0; {setup}; free_kb={free*1024}; total_kb=1; ram_min=1\n{t}\necho "$1 $3"'],
                           capture_output=True, text=True)
                return r.stdout.strip().split('\n')[-1]
        self.assertEqual(plan(12608, False, 1363, 700), 'ram_mb=12544 host_guard_mb=1024')
        self.assertEqual(plan(12608, True, 1363, 700), 'ram_mb=12544 host_guard_mb=1024')
        self.assertEqual(plan(13056, True, 1200, 600), 'ram_mb=12992 host_guard_mb=856')
        self.assertEqual(plan(13056, True, 1300, 900), 'ram_mb=12992 host_guard_mb=1156')  # 256 beside CMA
        self.assertEqual(plan(13056, True, 930, 600, 960), 'ram_mb=12992 host_guard_mb=856')
        self.assertIn('headroom', plan(12608, True, 930, 600, 960))
        self.assertIn('headroom', plan(13056, True, 850, 600, 850))
        self.assertIn('headroom', plan(13056, True, 1100, 900))
        # Linux at 2 GiB, its CMA areas in use.
        self.assertEqual(plan(13696, True, 700, 0), 'ram_mb=13632 host_guard_mb=512')
        for pool, lean in ((13056, False), (13100, True), (12480, True), (15488, True), (0, True)):
            self.assertIn('FAIL', plan(pool, lean, 1300, 600), (pool, lean))


if __name__ == '__main__':
    unittest.main()
