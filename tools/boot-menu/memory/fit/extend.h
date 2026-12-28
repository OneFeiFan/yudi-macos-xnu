/* SPDX-License-Identifier: APSL-2.0
 * Extend a verified layout only. No physical remap, no new guest protocol.
 * The same scratch area is reused after the small-block pass has finished. */
static void yudi_fill_ram(struct yudi_ram *r, fki_u64 boot, fki_u64 goal,
			  fki_u64 reserve, struct yudi_ram *tmp)
{
	const struct fki_region *first = &r->runs[0];
	fki_u64 before = r->owned, cursor = first->pa + first->size;
	fki_u64 span = (first->size - boot) * 64;
	fki_u64 limit;
	const char *stop = "goal";
	unsigned int calls = 0;
	int rc = 0;

	if (span > YUDI_MAX_SPAN)
		span = YUDI_MAX_SPAN;
	span &= ~(2 * YUDI_MIB - 1);
	limit = first->pa + span;
	if (limit > (1ULL << 48))
		limit = 1ULL << 48;
	while (r->owned < goal) {
		struct fki_region p = { 0 };

		if (r->nr >= YUDI_HANDLE_MAX) {
			stop = "slots";
			break;
		}
		if (cursor > limit || limit - cursor < YUDI_UNIT) {
			stop = "span";
			break;
		}
		if (yudi_host_free_bytes() < reserve + YUDI_UNIT) {
			stop = "guard";
			break;
		}
		calls++;
		rc = fki_contig_fill(cursor, limit, reserve, &p);
		if (rc) {
			stop = "host";
			break;
		}
		/* One returned handle has one owner, including on every failure.
		 * Previously accepted ranges are only borrowed by tmp. */
		yudi_copy_live(tmp, r);
		tmp->span = 0;
		tmp->gaps = 0;
		if (p.pa < cursor || p.pa > limit - YUDI_UNIT ||
		    p.size != YUDI_UNIT || yudi_ram_insert(tmp, p) ||
		    tmp->owned != r->owned + YUDI_UNIT || tmp->owned > goal ||
		    yudi_ram_finish(tmp, boot)) {
			fki_contig_free(&p);
			stop = "layout";
			break;
		}
		if (yudi_host_free_bytes() < reserve) {
			fki_contig_free(&p);
			stop = "post_guard";
			break;
		}
		yudi_copy_live(r, tmp);
		cursor = p.pa + p.size;
	}
	pr_info("YUDI_FKI_FILL1 stop=%s rc=%d calls=%u base_mib=%llu final_mib=%llu nr=%u gaps=%u\n",
		stop, rc, calls, (unsigned long long)(before >> 20),
		(unsigned long long)(r->owned >> 20), r->nr, r->gaps);
}
