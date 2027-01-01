/* SPDX-License-Identifier: APSL-2.0
 * One pool of 12608 MiB, or more from a lean kernel. Stage the KC in its
 * unused tail before the guest can run. The temporary bytes never overlap the
 * bootstrap. All pieces together have to be what the launcher expects. */
#include <linux/firmware.h>
#define FOX_LEAST_BYTES (12608 * YUDI_MIB)
#define FOX_SCRATCH (128 * YUDI_MIB)
#define FOX_MIN_FREE (512 * YUDI_MIB)

static fki_u64 fox_pool;
static unsigned int fox_big; /* the piece with the staging area at its end */

static inline void *fox_tail(const struct yudi_ram *r)
{
	return (char *)r->runs[fox_big].va + r->runs[fox_big].size - FOX_SCRATCH;
}

/* All pieces of the reservation, by address. A lean kernel may have several,
 * with memory of the host or of the firmware between them. The guest is told
 * of the holes, see yudi_ram_finish(). An older kernel knows no size 0. */
static inline int fox_claim_all(struct yudi_ram *r, fki_u64 pool)
{
	struct fki_region p = { 0 };
	int rc = fki_fox_claim(0, &p);

	if (rc == -ENODEV)
		rc = fki_fox_claim(pool, &p);
	while (!rc) {
		if (!p.handle || !p.va || !p.pa || !p.size || (p.pa & (2 * YUDI_MIB - 1)) ||
		    (p.size & (YUDI_UNIT - 1)) || p.pa > (1ULL << 48) - p.size ||
		    r->nr == YUDI_MAX_RUNS || r->owned + p.size > pool ||
		    (r->nr && p.pa < r->runs[r->nr - 1].pa + r->runs[r->nr - 1].size)) {
			fki_contig_free(&p);
			return -EINVAL;
		}
		r->runs[r->nr++] = p;
		r->owned += p.size;
		if (p.size > r->runs[fox_big].size)
			fox_big = r->nr - 1;
		if (r->owned == pool)
			break;
		memset(&p, 0, sizeof(p));
		rc = fki_fox_claim(0, &p);
	}
	return r->owned == pool ? 0 : rc ?: -EINVAL;
}

static inline int yudi_fox_stage(struct yudi_ram *r, const char *name,
				const void **data, unsigned long *len, fki_u64 guard,
				fki_u64 pool)
{
	const struct firmware *fw;
	int rc;

	if (!name || !data || !len || r->nr || r->owned || r->span || r->gaps ||
	    guard < FOX_MIN_FREE || guard >= YUDI_MAX_SPAN ||
	    pool < FOX_LEAST_BYTES || pool > YUDI_MAX_SPAN || (pool & (YUDI_UNIT - 1)))
		return -EINVAL;
	if (yudi_host_free_bytes() < guard)
		return -ENOSPC;
	fox_big = 0;
	rc = fox_claim_all(r, pool);
	if (rc) {
		yudi_ram_release(r);
		return rc;
	}
	fox_pool = pool;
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
	if (!r->nr || !fox_pool || r->owned != fox_pool || r->span || r->gaps ||
	    !boot || boot > YUDI_CHUNK || !min_ram || min_ram > target ||
	    target > YUDI_MAX_SPAN - boot || guard < FOX_MIN_FREE ||
	    guard >= YUDI_MAX_SPAN || min_ram + boot > r->owned ||
	    ((target + boot) & ~(YUDI_UNIT - 1)) != r->owned ||
	    /* The first piece holds the image and the first tables. */
	    boot + yudi_boot_reserve(r->runs[r->nr - 1].pa + r->runs[r->nr - 1].size - r->runs[0].pa) >
		    r->runs[0].size - (fox_big ? 0 : FOX_SCRATCH))
		return -EINVAL;
	if (yudi_host_free_bytes() < guard)
		return -ENOSPC;
	return yudi_ram_finish(r, boot);
}

static inline void yudi_fox_unstage(const struct yudi_ram *r)
{
	memset(fox_tail(r), 0, FOX_SCRATCH);
}
