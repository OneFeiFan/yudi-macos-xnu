/* SPDX-License-Identifier: APSL-2.0
 * Serial loader, pre-publication. The fifth rejected low run is pending[n-1].
 * The controller drops all five exactly once. Count adjacent low addresses
 * without moving the boot anchor or changing the host framebuffer mapping.
 */
static void yudi_anchor_low(struct yudi_ram *r, struct yudi_ram *trial,
			    struct fki_region *pending, unsigned int n,
			    struct fki_region *low, fki_u64 boot, fki_u64 goal,
			    fki_u64 guard)
{
	const struct fki_region *below[5] = { low, low+1, low+2, low+3, &pending[n-1] };
	fki_u64 cursor = r->runs[0].pa, total = 0, largest = 0, group = 0;
	fki_u64 window = (512ULL - ((img.vmlow >> 21) & 511ULL)) << 21;
	fki_u64 span = r->span, ready = 0;
	unsigned int bins[5] = { 0 }, kept = 0;
	const char *stop = "empty";
	for (unsigned int i = 1; i < 5; ++i) {
		const struct fki_region *p = below[i];
		unsigned int j = i;
		while (j && below[j-1]->pa < p->pa) {
			below[j] = below[j-1];
			--j;
		}
		below[j] = p;
	}
	for (unsigned int i = 0; i < 5; ++i) {
		const struct fki_region *p = below[i];
		fki_u64 end = p->pa + p->size;
		if (end == cursor)
			cursor = p->pa;
		group = p->size + (i && end == below[i-1]->pa ? group : 0);
		if (group > largest)
			largest = group;
		total += p->size;
	}
	/* Restore the last good owner. Do not use the scratch row containing
	 * the rejected lower PA. Keep host ownership per original handle. */
	for (unsigned int i = 0; i + 1 < n; ++i) {
		fki_u64 size = pending[i].size;
		ready += size;
		++bins[size == 32 * YUDI_MIB ? 0 : size == 16 * YUDI_MIB ? 1 :
		       size == 8 * YUDI_MIB ? 2 : size == 4 * YUDI_MIB ? 3 : 4];
	}
	if (n > 1) {
		stop = "layout";
		if (!ready || ready >= YUDI_UNIT || r->owned + ready > goal)
			goto done;
		yudi_copy_live(trial, r);
		trial->gaps = 0;
		trial->span = 0;
		for (unsigned int i = 0; i + 1 < n; ++i) {
			if (pending[i].pa < r->runs[0].pa ||
			    yudi_ram_insert(trial, pending[i]))
				goto done;
		}
		if (trial->owned != r->owned + ready || yudi_ram_finish(trial, boot))
			goto done;
		if (boot + yudi_boot_reserve(trial->span) > window) {
			stop = "window";
			goto done;
		}
		if (yudi_host_free_bytes() < guard) {
			stop = "guard";
			goto done;
		}
		yudi_copy_live(r, trial);
		kept = n - 1;
		stop = "accepted";
	}
done:
	for (unsigned int i = n; i > kept; --i)
		fki_contig_free(&pending[i-1]);
	for (unsigned int i = 4; i; --i)
		fki_contig_free(&low[i-1]);
	pr_info("YUDI_FKI_ANCHOR1 stop=%s first_mib=%llu span_mib=%llu low_mib=%llu largest_mib=%llu touch_mib=%llu ready_mib=%llu kept=%u gaps=%u n32=%u n16=%u n8=%u n4=%u n2=%u\n",
		stop, (unsigned long long)(r->runs[0].size >> 20), (unsigned long long)(span >> 20),
		(unsigned long long)(total >> 20), (unsigned long long)(largest >> 20),
		(unsigned long long)((r->runs[0].pa - cursor) >> 20), (unsigned long long)(ready >> 20),
		kept, r->gaps, bins[0], bins[1], bins[2], bins[3], bins[4]);
}
