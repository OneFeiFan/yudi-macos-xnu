/* SPDX-License-Identifier: APSL-2.0
 * One measured 12608 MiB pool. Stage the KC in its unused tail before
 * the guest can run. The temporary bytes never overlap the bootstrap. */
#include <linux/firmware.h>
#define FOX_LARGE_BYTES (12608 * YUDI_MIB)
#define FOX_SCRATCH (128 * YUDI_MIB)
#define FOX_MIN_FREE (1024 * YUDI_MIB)

static inline void *fox_tail(const struct yudi_ram *r)
{
	return (char *)r->runs[0].va + FOX_LARGE_BYTES - FOX_SCRATCH;
}

static inline int yudi_fox_stage(struct yudi_ram *r, const char *name,
				const void **data, unsigned long *len, fki_u64 guard)
{
	const struct firmware *fw;
	struct fki_region p = { 0 };
	int rc;

	if (!name || !data || !len || r->nr || r->owned || r->span || r->gaps ||
	    guard < FOX_MIN_FREE || guard >= YUDI_MAX_SPAN)
		return -EINVAL;
	if (yudi_host_free_bytes() < guard)
		return -ENOSPC;
	rc = fki_fox_claim(FOX_LARGE_BYTES, &p);
	if (rc)
		return rc;
	if (!p.handle || !p.va || !p.pa || p.size != FOX_LARGE_BYTES ||
	    p.pa > (1ULL << 48) - p.size || (p.pa & (2 * YUDI_MIB - 1))) {
		fki_contig_free(&p);
		return -EINVAL;
	}
	r->runs[0] = p;
	r->nr = 1;
	r->owned = p.size;
	rc = request_firmware_into_buf(&fw, name, NULL, fox_tail(r), FOX_SCRATCH);
	if (!rc) {
		if (fw->data != fox_tail(r) || !fw->size || fw->size > FOX_SCRATCH) {
			rc = -EINVAL;
		} else {
			*data = fw->data;
			*len = fw->size;
		}
		/* The caller owns the supplied storage. Only the firmware
		 * descriptor is released here. */
		release_firmware(fw);
	}
	if (rc)
		yudi_ram_release(r);
	return rc;
}

static inline int yudi_fox_alloc(struct yudi_ram *r, fki_u64 boot,
				fki_u64 min_ram, fki_u64 target, fki_u64 guard)
{
	if (r->nr != 1 || r->owned != FOX_LARGE_BYTES || r->span || r->gaps ||
	    !boot || boot > YUDI_CHUNK || !min_ram || min_ram > target ||
	    target > YUDI_MAX_SPAN - boot || guard < FOX_MIN_FREE ||
	    guard >= YUDI_MAX_SPAN || min_ram + boot > r->owned ||
	    ((target + boot) & ~(YUDI_UNIT - 1)) != r->owned ||
	    boot + yudi_boot_reserve(r->owned) > r->owned - FOX_SCRATCH)
		return -EINVAL;
	if (yudi_host_free_bytes() < guard)
		return -ENOSPC;
	return yudi_ram_finish(r, boot);
}

static inline void yudi_fox_unstage(const struct yudi_ram *r)
{
	memset(fox_tail(r), 0, FOX_SCRATCH);
}
