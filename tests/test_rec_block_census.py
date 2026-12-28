# SPDX-License-Identifier: MIT
"""Truth table and boundary verification for the REC page flag census."""
import subprocess as sp
import tempfile
import unittest
from pathlib import Path

MEM=Path(__file__).resolve().parents[1]/'tools/boot-menu/memory'
CASE=r"""
#define main probe_main
#include "block-census.c"
#undef main
#include <assert.h>
#include <string.h>
int main(void) {
    uint64_t buf[512];
    FILE *fp = tmpfile();
    assert(fp);
    struct counts c={0};
    add(&c,FLAG(NOPAGE)); add(&c,FLAG(OFFLINE));
    add(&c,FLAG(SLAB)); add(&c,FLAG(PGTABLE)); add(&c,(UINT64_C(1)<<32));
    add(&c,FLAG(LRU)|FLAG(DIRTY));
    add(&c,FLAG(LRU)|FLAG(WRITEBACK)); add(&c,FLAG(LRU)|FLAG(SWAPBACKED));
    add(&c,FLAG(LRU)); add(&c,0);
    assert(c.missing==2 && c.fixed==3 && c.written==2 && c.anon==1 &&
           c.cache==1 && c.unknown==1);
    assert(scan(fileno(fp))!=0);
    for (int i=0;i<512;i++) buf[i]=FLAG(BUDDY);
    for (int i=0;i<32;i++) assert(fwrite(buf,8,512,fp)==512);
    buf[0]=FLAG(LRU);
    assert(fwrite(buf,8,512,fp)==512);
    buf[0]=FLAG(LRU)|FLAG(WRITEBACK);
    assert(fwrite(buf,8,512,fp)==512);
    buf[0]=FLAG(NOPAGE);
    assert(fwrite(buf,8,512,fp)==512);
    buf[0]=0;
    assert(fwrite(buf,8,2,fp)==2);
    rewind(fp);
    assert(scan(fileno(fp))==0);
    assert(fputc(0,fp)!=EOF);
    rewind(fp);
    assert(scan(fileno(fp))!=0);
    fclose(fp);
    return 0;
}
"""

class Census(unittest.TestCase):
    def test_aggregate(self):
        with tempfile.TemporaryDirectory() as d:
            exe=Path(d)/'t'
            sp.run(['cc','-std=c11','-O2','-Wall','-Wextra','-Werror','-I', MEM,
                    '-x','c','-','-o',exe],input=CASE,text=True,check=True)
            lines=sp.check_output([exe],text=True).splitlines()
            self.assertEqual(len(lines),10)
            self.assertIn('mib=2 buddy=32 clean_lru_file=1 dirty_lru_file=1',lines[1])
            self.assertIn('partial=2 sparse=2 sparse_free_kib=4088',lines[1])
            self.assertIn('mib=4 buddy=16 clean_lru_file=0 dirty_lru_file=1',lines[2])
            self.assertIn('mib=64 buddy=1 ',lines[6])
            self.assertIn('mib=128 buddy=0 ',lines[7])
            self.assertTrue(lines[7].endswith('partial=1 sparse=0 sparse_free_kib=0'))
            self.assertNotIn('0x',''.join(lines))

if __name__=='__main__':
    unittest.main()
