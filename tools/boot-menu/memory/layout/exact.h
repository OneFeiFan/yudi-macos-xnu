/* SPDX-License-Identifier: APSL-2.0
 * Bounded one-shot candidate for the 4 KiB, MAX_ORDER=11 REC host.
 * All state is private to the serial module load. The ordinary FKI handles
 * and allocator remain untouched; exact allocations never enter FKI free.
 */
static struct fki_region yudi_exact_pool[YUDI_PICK_MAX];

static void yudi_drop_exact(struct fki_region *p)
{
	if (p->va)
		free_pages_exact(p->va, p->size);
	*p = (struct fki_region){0};
}

static void yudi_release_chunk(struct fki_region *p)
{
	unsigned long key = (unsigned long)p->handle;
	unsigned long base = (unsigned long)yudi_exact_pool;
	if (key < base || key - base >= sizeof(yudi_exact_pool)) {
		fki_contig_free(p);
		return;
	}
	/* Use only an exact pointer into the persistent ledger, never a
	 * freelist pointer reconstructed from a physical address. */
	for (unsigned int i = 0; i < YUDI_PICK_MAX; i++) {
		struct fki_region *saved = &yudi_exact_pool[i];
		if (saved == p->handle && saved->va == p->va &&
		    saved->pa == p->pa && saved->size == p->size && saved->va) {
			yudi_drop_exact(saved);
			return;
		}
	}
	pr_err("YUDI_FKI_LAYOUT1_OWNER_MISMATCH\n");
}

static void yudi_try_exact(struct yudi_ram *r, struct yudi_ram *trial,
			   fki_u64 boot, fki_u64 goal, fki_u64 guard)
{
	/* No __GFP_MOVABLE / __GFP_CMA, direct reclaim, kswapd or reserves.
	 * Use the original returned VA and allocation length for free_pages_exact.
	 * Keep all borrowed DMA users pinned by the existing module lifetime. */
	const gfp_t flags = __GFP_ZERO | __GFP_ZEROTAGS | __GFP_NOWARN | __GFP_NOMEMALLOC;
	unsigned int n = 0, calls = 0, n4 = 0, n2 = 0, before = r->nr;
	unsigned int gaps = r->gaps;
	fki_u64 held = 0, selected = 0, chunk = 4 * YUDI_MIB;
	const char *stop = "short";
	_Static_assert(PAGE_SHIFT == 12 && MAX_ORDER == 11, "wrong REC host for exact pages");
	if (goal < r->owned || goal - r->owned < YUDI_UNIT ||
	    r->nr > YUDI_HANDLE_MAX - YUDI_PICK_GROUP)
		return;
	for (unsigned int i = 0; i < YUDI_PICK_MAX; ++i)
		if (yudi_exact_pool[i].va)
			return;
	while (n < YUDI_PICK_MAX && held + chunk <= YUDI_PICK_EXTRA) {
		struct fki_region *p = &yudi_exact_pool[n];
		fki_u64 free_bytes = yudi_host_free_bytes();
		fki_u64 needed = held < YUDI_UNIT ? YUDI_UNIT - held : chunk;
		if (free_bytes < guard + needed) {
			stop = "guard";
			break;
		}
		++calls;
		p->va = alloc_pages_exact(chunk, flags);
		if (!p->va) {
			if (chunk == YUDI_PICK_PAGE)
				break;
			chunk = YUDI_PICK_PAGE;
			continue;
		}
		p->size = chunk;
		p->pa = virt_to_phys(p->va);
		p->handle = p;
		++n;
		held += chunk;
		if (yudi_host_free_bytes() < guard) {
			stop = "post_guard";
			goto drop;
		}
	}
	if (held >= YUDI_UNIT) {
		selected = yudi_pick_group(r, trial, yudi_exact_pool, n, boot);
		stop = "no_fit";
		if (selected && yudi_host_free_bytes() < guard) {
			selected = 0;
			stop = "post_guard";
		}
	}
drop:
	for (unsigned int i = 0; i < n; i++) {
		if (!(selected & (1ULL << i)))
			yudi_drop_exact(&yudi_exact_pool[i]);
		else if (yudi_exact_pool[i].size == 4 * YUDI_MIB)
			++n4;
		else
			++n2;
	}
	if (selected) {
		yudi_copy_live(r, trial);
		stop = "accepted";
	}
	pr_info("YUDI_FKI_LAYOUT1 stop=%s calls=%u found=%u peak_mib=%llu n4=%u n2=%u base_nr=%u nr=%u base_gaps=%u gaps=%u\n",
		stop, calls, n, (unsigned long long)(held >> 20), n4, n2,
		before, r->nr, gaps, r->gaps);
}
