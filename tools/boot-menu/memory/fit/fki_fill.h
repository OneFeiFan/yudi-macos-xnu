// SPDX-License-Identifier: GPL-2.0-only
/* Only linked into the opt-in built-in FKI. Old alloc/free entry points
 * are unchanged. This routine is never invoked by a legacy xnu.ko.
 * page flags are hints only: Linux's isolator and allocator own the pages
 * right up to a successful alloc_contig_range(). */
#include <linux/memory_hotplug.h>
#include <linux/sched/signal.h>
#include <linux/vmstat.h>

#define FIT_PAGES (SZ_64M >> PAGE_SHIFT)
#define FIT_STEP MAX_ORDER_NR_PAGES
#define FIT_TRIES 8

struct fki_fit_stats {
	unsigned int scanned, unusable, excluded, busy, attempts;
	unsigned long reclaimed, moved;
};

static bool fki_fit_headroom(unsigned long floor)
{
	unsigned long free = global_zone_page_state(NR_FREE_PAGES);
	unsigned long cma = global_zone_page_state(NR_FREE_CMA_PAGES);

	return free >= cma && free - cma >= floor;
}

/* Each step spans every pageblock that the kernel isolates. Skip any
 * non-MOVABLE type, including device CMA, and never cross a zone or hole.
 * Holding the memory hotplug read lock keeps section metadata present.
 * Avoid following pointers in live pages. Do not infer ownership here. */
static bool fki_fit_step(unsigned long pfn, struct zone *zone,
			 struct fki_fit_stats *st)
{
	unsigned long i;

	st->scanned++;
	for (i = 0; i < FIT_STEP; i++) {
		struct page *pg = pfn_valid(pfn + i) ? pfn_to_online_page(pfn + i) : NULL;
		unsigned long f;

		if (!pg || page_zone(pg) != zone) {
			st->unusable++;
			return false;
		}
		if (!(i % pageblock_nr_pages) &&
		    get_pageblock_migratetype(pg) != MIGRATE_MOVABLE) {
			st->excluded++;
			return false;
		}
		f = READ_ONCE(pg->flags);
		if ((f & (BIT(PG_reserved) | BIT(PG_slab) | BIT(PG_unevictable) |
			  BIT(PG_writeback) | BIT(PG_locked) | BIT(PG_dirty))) ||
		    PageCompound(pg) || (page_ref_count(pg) && !(f & BIT(PG_lru)))) {
			st->busy++;
			return false;
		}
	}
	return true;
}

/* One fixed-size segment in [start,limit). No cursor or reservation outlives
 * a request. Return via the ordinary fki_contig_free() path. */
int fki_contig_fill(fki_u64 start, fki_u64 limit, fki_u64 reserve,
		    struct fki_region *r)
{
	struct fki_fit_stats st = {};
	unsigned long pfn, end, floor, run = 0;
	struct zone *zone = NULL;
	struct page *pg = NULL;
	int err = -ENOMEM;

	BUILD_BUG_ON(PAGE_SHIFT != 12 || FIT_PAGES % FIT_STEP);
	if (!r || !start || start >= limit || limit > (1ULL << 48) ||
	    limit - start > (16ULL << 30) || reserve < SZ_64M ||
	    reserve >= (16ULL << 30) || ((start | limit | reserve) & ~PAGE_MASK) ||
	    FIT_STEP % pageblock_nr_pages || carve_mb || reserve_mb)
		return -EINVAL;

	floor = reserve >> PAGE_SHIFT;
	if (!fki_fit_headroom(floor + FIT_PAGES))
		return -ENOSPC;
	end = limit >> PAGE_SHIFT;
	get_online_mems();
	for (pfn = ALIGN(start >> PAGE_SHIFT, FIT_STEP);
	     pfn + FIT_STEP <= end; pfn += FIT_STEP) {
		struct acr_info info = {};
		struct page *first;
		unsigned long head;

		if (fatal_signal_pending(current)) {
			err = -EINTR;
			break;
		}
		cond_resched();
		first = pfn_valid(pfn) ? pfn_to_online_page(pfn) : NULL;
		if (!first) {
			st.scanned++;
			st.unusable++;
			run = 0;
			continue;
		}
		if (zone != page_zone(first)) {
			zone = page_zone(first);
			run = 0;
		}
		if (!fki_fit_step(pfn, zone, &st)) {
			run = 0;
			continue;
		}
		run += FIT_STEP;
		if (run < FIT_PAGES)
			continue;
		if (!fki_fit_headroom(floor + FIT_PAGES)) {
			err = -ENOSPC;
			break;
		}
		head = pfn + FIT_STEP - FIT_PAGES;
		st.attempts++;
		err = alloc_contig_range(head, head + FIT_PAGES, MIGRATE_MOVABLE,
					 GFP_KERNEL | __GFP_NOWARN | __GFP_NORETRY, &info);
		st.reclaimed += info.nr_reclaimed;
		st.moved += info.nr_migrated;
		if (!err) {
			if (!fki_fit_headroom(floor) || fatal_signal_pending(current)) {
				free_contig_range(head, FIT_PAGES);
				err = fatal_signal_pending(current) ? -EINTR : -ENOSPC;
			} else {
				pg = pfn_to_page(head);
			}
			break;
		}
		if (err != -EBUSY || st.attempts == FIT_TRIES)
			break;
		run = 0;
	}
	put_online_mems();
	pr_info("YUDI_FKI_FIT1 rc=%d steps=%u invalid=%u excluded=%u busy=%u tries=%u reclaimed=%lu migrated=%lu\n",
		err, st.scanned, st.unusable, st.excluded, st.busy, st.attempts,
		st.reclaimed, st.moved);
	if (err)
		return err;
	r->va = page_address(pg);
	memset(r->va, 0, SZ_64M);
	r->pa = page_to_phys(pg);
	r->size = SZ_64M;
	r->handle = pg;
	return 0;
}
EXPORT_SYMBOL(fki_contig_fill);
