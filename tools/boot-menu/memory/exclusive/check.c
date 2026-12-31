// SPDX-License-Identifier: GPL-2.0-only
/* QEMU-only exercise of the actual claim ABI and the host module adapter. */
#include <linux/module.h>
#include <linux/mm.h>
#include <linux/fki.h>
#include <linux/sysinfo.h>
#include <linux/sizes.h>
static fki_u64 yudi_host_free_bytes(void)
{
	struct sysinfo si;
	si_meminfo(&si);
	return (fki_u64)si.freeram * si.mem_unit;
}
#include "fki_extents.h"
#include "claim.h"
static struct yudi_ram pool;
static int __init run(void)
{
	struct fki_region other = {};
	const fki_u64 bytes = TEST_MIB * YUDI_MIB;
	const fki_u64 reserve = (TEST_MIB == 12608 ? 1024 : 4096) * YUDI_MIB;
	int rc, pass;
	unsigned char *p;
	u64 first = 0;

	/* A reserved session must also close both ordinary FKI allocators. */
	if (fki_contig_alloc(SZ_2M, &other) != -EBUSY ||
	    fki_contig_fill(SZ_1G, 2ULL * SZ_1G, SZ_64M, &other) != -EINVAL ||
	    fki_fox_claim(bytes - SZ_2M, &other) != -ENODEV)
		goto failed;
	for (pass = 0; pass < 2; pass++) {
		pr_info("FOX_VM claim=%d\n", pass+1);
#if TEST_MIB == 12608
		{
			const void *source = NULL;
			unsigned long len = 0;

			if (yudi_fox_stage(&pool, "fox-test.bin", &source, &len, reserve, bytes) ||
			    len != 12 || source != fox_tail(&pool) ||
			    memcmp(source, "FOX-KC-PROBE", len))
				goto failed;
			yudi_fox_unstage(&pool);
			if (memchr_inv(source, 0, len))
				goto failed;
		}
#endif
		rc = yudi_fox_alloc(&pool, 94863360, 3072 * YUDI_MIB,
				    bytes - 64 * YUDI_MIB, reserve);
		if (rc || pool.nr != 1 || pool.owned != bytes ||
		    pool.span != bytes || pool.gaps)
			goto failed;
		if (fki_fox_claim(bytes, &other) != -EBUSY)
			goto failed;
		if (!pass)
			first = pool.runs[0].pa;
		if (first != pool.runs[0].pa || !IS_ALIGNED(first, SZ_2M))
			goto failed;
		p = yudi_ram_va(&pool, first, bytes);
		if (!p || yudi_ram_va(&pool, first+bytes-1, 2) ||
		    yudi_ram_va(&pool, first-1, 1) ||
		    !PageReserved(virt_to_page(p)) ||
		    !PageReserved(virt_to_page(p+bytes-1)) ||
		    p[0] || p[bytes-1] || p[bytes/2])
			goto failed;
		p[0] = p[bytes-1] = p[bytes/2] = 42;
		yudi_ram_release(&pool);
		if (pool.nr || pool.owned || pool.span)
			goto failed;
	}
	pr_info("FOX_VM PASS pool_mib=%d claims=2 busy=1 reserved=1 cleared=1\n", TEST_MIB);
	return 0;
failed:
	pr_err("FOX_VM FAIL pass or memory invariant\n");
	return -EINVAL;
}
module_init(run);
MODULE_LICENSE("GPL");
