/* SPDX-License-Identifier: APSL-2.0
 * Single fixed region from the paired FKI. No fallback into host memory.
 * The ordinary guest address/holes contract and DMA lifetime still apply. */
static inline int yudi_fox_alloc(struct yudi_ram *r, fki_u64 boot,
				fki_u64 min_ram, fki_u64 target, fki_u64 reserve)
{
	struct fki_region p = { 0 };
	fki_u64 size;
	int rc;

	if (r->nr || r->owned || r->gaps || r->span || !boot || boot > YUDI_CHUNK ||
	    !min_ram || min_ram > target || target > YUDI_MAX_SPAN - boot ||
	    reserve < 4096 * YUDI_MIB || reserve >= YUDI_MAX_SPAN)
		return -EINVAL;
	size = (target + boot) & ~(YUDI_UNIT - 1);
	if (size < min_ram + boot || size < 8192 * YUDI_MIB || size > 10240 * YUDI_MIB)
		return -EINVAL;
	/* The pool was already deducted before Linux counted MemFree. */
	if (yudi_host_free_bytes() < reserve)
		return -ENOSPC;
	rc = fki_fox_claim(size, &p);
	if (rc)
		return rc;
	if (!p.handle || !p.va || !p.pa || p.size != size ||
	    p.pa > (1ULL << 48) - size || (p.pa & (2 * YUDI_MIB - 1))) {
		fki_contig_free(&p);
		return -EINVAL;
	}
	r->runs[0] = p;
	r->nr = 1;
	r->owned = size;
	rc = yudi_ram_finish(r, boot);
	if (!rc && yudi_host_free_bytes() < reserve)
		rc = -ENOSPC;
	if (rc)
		yudi_ram_release(r);
	return rc;
}
