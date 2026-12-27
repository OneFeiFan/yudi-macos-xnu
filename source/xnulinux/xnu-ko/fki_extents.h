/* SPDX-License-Identifier: APSL-2.0
 * yudi: bounded real-PA allocations over the existing fki_contig_alloc ABI.
 * Same code is used in xnu.ko and the offline mock allocator tests.
 */
#pragma once

#define YUDI_MAX_RUNS 64U
#define YUDI_MIB (1ULL << 20)
#define YUDI_MAX_SPAN (16ULL << 30)
#define YUDI_UNIT (64 * YUDI_MIB)
#define YUDI_CHUNK (512 * YUDI_MIB)

struct yudi_gap { fki_u64 base, size; };
struct yudi_ram {
	struct fki_region runs[YUDI_MAX_RUNS];
	struct yudi_gap holes[YUDI_MAX_RUNS - 1];
	unsigned int nr, gaps;
	fki_u64 owned, span;
};

/* A PA is never converted by subtracting the lowest PA from a concatenated
 * mapping. In particular a host DMA request cannot cross a gap. */
static inline void *yudi_ram_va(const struct yudi_ram *r, fki_u64 pa, fki_u64 len)
{
	unsigned int lo = 0, hi = r->nr;
	if (!len)
		return NULL;
	while (lo < hi) {
		unsigned int mid = lo + (hi - lo) / 2;
		const struct fki_region *p = &r->runs[mid];
		if (pa < p->pa)
			hi = mid;
		else if (pa - p->pa >= p->size)
			lo = mid + 1;
		else if (len <= p->size - (pa - p->pa))
			return (char *)p->va + (pa - p->pa);
		else
			return NULL;
	}
	return NULL;
}

static inline void yudi_ram_release(struct yudi_ram *r)
{
	while (r->nr)
		fki_contig_free(&r->runs[--r->nr]);
	r->span = r->owned = 0;
	r->gaps = 0;
}

/* This is a session allocator, never remove a run while XNU or a dma-buf
 * can still reference it. Only normal CMA / alloc_contig_pages allocations
 * on the pinned 5.10 host are eligible. Reject the old fixed carve / reserve. */
static inline int yudi_ram_insert(struct yudi_ram *r, struct fki_region p)
{
	unsigned int i = 0;
	if (!p.va || !p.handle || !p.size || !p.pa ||
	    (unsigned long)p.handle == 4 || ((unsigned long)p.handle & 2) ||
	    ((p.pa | p.size) & ((2 * YUDI_MIB) - 1)) ||
	    p.pa >= (1ULL << 48) || p.size > (1ULL << 48) - p.pa ||
	    r->nr == YUDI_MAX_RUNS)
		return -EINVAL;
	while (i < r->nr && r->runs[i].pa < p.pa)
		++i;
	if ((i && r->runs[i - 1].pa + r->runs[i - 1].size > p.pa) ||
	    (i < r->nr && p.pa + p.size > r->runs[i].pa))
		return -EINVAL;
	for (unsigned int n = r->nr; n > i; --n)
		r->runs[n] = r->runs[n - 1];
	r->runs[i] = p;
	r->nr++;
	r->owned += p.size;
	return 0;
}

static inline fki_u64 yudi_boot_reserve(fki_u64 span)
{
	return span / 64 > YUDI_UNIT ? span / 64 : YUDI_UNIT;
}

static inline int yudi_ram_finish(struct yudi_ram *r, fki_u64 boot)
{
	if (!r->nr || r->gaps)
		return -EINVAL;
	const struct fki_region *last = &r->runs[r->nr - 1];
	r->span = last->pa + last->size - r->runs[0].pa;
	/* K27's initial tables and VM metadata must fit in the lowest block.
	 * The gap-aware guest reserves at least 1/64 of the physical span. */
	fki_u64 early = yudi_boot_reserve(r->span);
	if (r->span > YUDI_MAX_SPAN || boot > r->runs[0].size ||
	    early > r->runs[0].size - boot)
		return -ERANGE;
	fki_u64 missing = 0;
	for (unsigned int i = 1; i < r->nr; ++i) {
		fki_u64 end = r->runs[i-1].pa + r->runs[i-1].size;
		if (r->runs[i].pa != end) {
			fki_u64 length = r->runs[i].pa - end;
			r->holes[r->gaps++] = (struct yudi_gap){ end, length };
			missing += length;
		}
	}
	return missing == r->span - r->owned ? 0 : -EINVAL;
}

/* The caller supplies an explicit lower bound and host reserve, both in
 * bytes. Re-evaluate actual free RAM before each request, not nominal SKU.
 * Never allocate the old all-in-one fallback on a failed split request. */
static inline int yudi_ram_alloc(struct yudi_ram *r, fki_u64 boot, fki_u64 min_ram,
				fki_u64 target, fki_u64 reserve)
{
	int err = -ENOMEM;
	if (r->nr || r->owned || r->span || r->gaps || !boot || boot > YUDI_CHUNK ||
	    !min_ram || min_ram > target || target > YUDI_MAX_SPAN - boot ||
	    !reserve || reserve >= YUDI_MAX_SPAN)
		return -EINVAL;
	fki_u64 goal = (target + boot) & ~(YUDI_UNIT - 1);
	fki_u64 floor = min_ram + boot;
	fki_u64 chunk = YUDI_CHUNK;
	if (goal < floor)
		return -EINVAL;
	while (r->owned < goal && r->nr < YUDI_MAX_RUNS) {
		struct fki_region run = { 0 };
		fki_u64 free_bytes = yudi_host_free_bytes();
		if (free_bytes <= reserve)
			break;
		while (chunk > goal - r->owned || chunk > free_bytes - reserve)
			chunk >>= 1;
		if (chunk < YUDI_UNIT)
			break;
		err = fki_contig_alloc(chunk, &run);
		if (err == -ENOMEM) {
			chunk >>= 1;
			continue;
		}
		if (err)
			goto rollback;
		/* A small final allocation below the bootstrap run can make
		 * an already viable set unusable. Never replace the boot area
		 * with one that cannot hold the initial image and page tables. */
		if (r->nr && run.size == chunk && r->owned >= floor &&
		    run.pa < r->runs[0].pa && run.size <= r->runs[0].pa - run.pa &&
		    run.size < boot + yudi_boot_reserve(
			    r->runs[r->nr - 1].pa + r->runs[r->nr - 1].size - run.pa)) {
			fki_contig_free(&run);
			break;
		}
		err = run.size == chunk ? yudi_ram_insert(r, run) : -EINVAL;
		if (err) {
			fki_contig_free(&run);
			goto rollback;
		}
		if (yudi_host_free_bytes() < reserve) {
			err = -ENOMEM;
			goto rollback;
		}
	}
	if (r->owned < floor) {
		err = -ENOMEM;
		goto rollback;
	}
	err = yudi_ram_finish(r, boot);
	if (!err)
		return 0;
rollback:
	yudi_ram_release(r);
	return err;
}
