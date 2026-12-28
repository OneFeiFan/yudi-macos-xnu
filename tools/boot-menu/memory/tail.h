/* SPDX-License-Identifier: APSL-2.0
 * REC opt-in only. Called once from the serial XNU loader, before publication.
 * The scratch copy aliases existing handles. Never free it as a second RAM.
 */
static void yudi_ram_tail(struct yudi_ram *r, fki_u64 boot, fki_u64 goal,
			  fki_u64 reserve)
{
	static struct yudi_ram trial; /* too large for the kernel stack */
	struct fki_region pending[8], low[4];
	fki_u64 start = r->owned, chunk = YUDI_UNIT / 2;
	unsigned int n = 0, skipped = 0, calls = 0, oom = 0;
	unsigned int initial = r->nr, split[3] = { 0 };
	const char *stop = "goal";

	while (r->owned < goal) {
		fki_u64 left = YUDI_UNIT;
		trial = *r;
		trial.span = 0;
		trial.gaps = 0;
		while (left) {
			struct fki_region p = { 0 };
			int rc;
			if (left / chunk > YUDI_MAX_RUNS - trial.nr) {
				stop = "slots";
				goto done;
			}
			if (yudi_host_free_bytes() < reserve + left) {
				stop = "guard";
				goto done;
			}
			/* At most 64 new slots, four low addresses and three misses.
			 * Never retry an immediately released first-fit address. */
			if (calls >= YUDI_MAX_RUNS + 7) {
				stop = "limit";
				goto done;
			}
			++calls;
			rc = fki_contig_alloc(chunk, &p);
			if (rc == -ENOMEM) {
				++oom;
				if (chunk == YUDI_UNIT / 8) {
					stop = "oom8";
					goto done;
				}
				chunk >>= 1;
				continue;
			}
			if (rc) {
				stop = "error";
				goto done;
			}
			pending[n++] = p;
			if (yudi_host_free_bytes() < reserve) {
				stop = "post_guard";
				goto done;
			}
			if (p.size != chunk || yudi_ram_insert(&trial, p)) {
				stop = "invalid";
				goto done;
			}
			if (p.pa < r->runs[0].pa) {
				/* Sorted at index zero. Keep the boot run exactly fixed. */
				if (skipped == 4) {
					stop = "low";
					goto done;
				}
				low[skipped++] = pending[--n];
				for (unsigned int i = 1; i < trial.nr; ++i)
					trial.runs[i - 1] = trial.runs[i];
				--trial.nr;
				trial.owned -= chunk;
				continue;
			}
			left -= chunk;
		}
		if (trial.owned != r->owned + YUDI_UNIT || trial.owned > goal ||
		    yudi_ram_finish(&trial, boot)) {
			stop = "layout";
			break;
		}
		*r = trial;
		while (n) {
			fki_u64 size = pending[--n].size;
			++split[size == YUDI_UNIT / 2 ? 0 : size == YUDI_UNIT / 4 ? 1 : 2];
		}
	}
done:
	for (unsigned int i = n; i; --i)
		fki_contig_free(&pending[i - 1]);
	for (unsigned int i = skipped; i; --i)
		fki_contig_free(&low[i - 1]);
	pr_info("YUDI_FKI_TAIL1 stop=%s base_mib=%llu base_nr=%u final_mib=%llu nr=%u calls=%u oom=%u low=%u partial=%u n32=%u n16=%u n8=%u\n",
		stop, (unsigned long long)(start >> 20), initial,
		(unsigned long long)(r->owned >> 20), r->nr, calls, oom, skipped, n,
		split[0], split[1], split[2]);
}
