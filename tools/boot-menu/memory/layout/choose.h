/* SPDX-License-Identifier: APSL-2.0
 * Startup only, under the same single-owner rule as yudi_ram_tail.
 * The input is already held and the caller retains ownership. No PA request,
 * migration, release or publication here. Preserve the individual handles.
 */
#pragma once

#define YUDI_PICK_MAX 40U
#define YUDI_PICK_PAGE (2 * YUDI_MIB)
#define YUDI_PICK_GROUP (YUDI_UNIT / YUDI_PICK_PAGE)
#define YUDI_PICK_EXTRA (80 * YUDI_MIB)
#define YUDI_PICK_INF 0x7fffffff
#define YUDI_PICK_HOLE (1 << 20)

struct yudi_pick_score {
	fki_u64 mask;
	int cost;
};

static inline void yudi_pick_offer(struct yudi_pick_score *slot, int cost, fki_u64 mask)
{
	if (cost < slot->cost) {
		slot->cost = cost;
		slot->mask = mask;
	}
}

/* Return the mask of original input indices, 0 if no safe complete group
 * exists. trial must be the loader's private scratch table, never the owner.
 * Only a nonzero return makes its contents valid. */
static fki_u64 yudi_pick_group(const struct yudi_ram *r, struct yudi_ram *trial,
			       const struct fki_region *pool, unsigned int n, fki_u64 boot)
{
	/* Two rows in module storage. No full owner table on the stack. */
	static struct yudi_pick_score dp[2][YUDI_PICK_GROUP + 1][2];
	unsigned int order[YUDI_PICK_MAX], usable = 0, row = 0;
	fki_u64 total = 0, previous_end = 0, max_span;
	struct yudi_pick_score choice;
	if (!r || !trial || trial == r || !pool || !n || n > YUDI_PICK_MAX ||
	    !r->nr || r->nr > YUDI_HANDLE_MAX - YUDI_PICK_GROUP ||
	    r->gaps >= YUDI_MAX_RUNS || !r->span || r->owned > r->span ||
	    r->owned % YUDI_UNIT || !boot || r->runs[0].size < boot + YUDI_UNIT ||
	    boot > YUDI_CHUNK || r->runs[0].size > YUDI_CHUNK)
		return 0;
	max_span = (r->runs[0].size - boot) * 64;
	if (max_span > YUDI_MAX_SPAN)
		max_span = YUDI_MAX_SPAN;
	if (r->span > max_span)
		return 0;
	for (unsigned int i = 0; i < n; ++i) {
		const struct fki_region *p = &pool[i];
		unsigned int j;
		if ((p->size != YUDI_PICK_PAGE && p->size != 2 * YUDI_PICK_PAGE) ||
		    !p->pa || p->pa > (1ULL << 48) - p->size ||
		    (p->pa & (YUDI_PICK_PAGE - 1)) || !p->va || !p->handle ||
		    (unsigned long)p->handle == 4 || ((unsigned long)p->handle & 2))
			return 0;
		total += p->size;
		if (total > YUDI_PICK_EXTRA)
			return 0;
		for (j = 0; j < i; j++)
			if (pool[j].handle == p->handle ||
			    (p->pa < pool[j].pa + pool[j].size && pool[j].pa < p->pa + p->size))
				return 0;
		for (j = 0; j < r->nr; j++)
			if (r->runs[j].handle == p->handle)
				return 0;
		if (p->pa < r->runs[0].pa) {
			if (p->pa + p->size > r->runs[0].pa)
				return 0;
			continue;
		}
		if (p->pa + p->size - r->runs[0].pa > max_span)
			continue;
		for (j = usable; j && pool[order[j-1]].pa > p->pa; --j)
			order[j] = order[j-1];
		order[j] = i;
		++usable;
	}
	if (total < YUDI_UNIT)
		return 0;
	for (unsigned int i = 0; i <= YUDI_PICK_GROUP; ++i)
		dp[0][i][0].cost = dp[0][i][1].cost = YUDI_PICK_INF;
	dp[0][0][0] = (struct yudi_pick_score){0, 0};
	for (unsigned int i = 0; i < usable; ++i) {
		const struct fki_region *p = &pool[order[i]];
		unsigned int hi = r->nr, lo = 0, next = row ^ 1, units = p->size / YUDI_PICK_PAGE;
		fki_u64 left, right = YUDI_MAX_SPAN, end = p->pa + p->size;
		int touch;
		while (lo < hi) {
			unsigned int mid = lo + (hi - lo) / 2;
			if (r->runs[mid].pa < p->pa)
				lo = mid + 1;
			else
				hi = mid;
		}
		if (!lo || r->runs[lo-1].pa + r->runs[lo-1].size > p->pa ||
		    (lo < r->nr && end > r->runs[lo].pa))
			return 0;
		left = p->pa - r->runs[lo-1].pa - r->runs[lo-1].size;
		if (lo < r->nr)
			right = r->runs[lo].pa - end;
		touch = (left == 0) + (right == 0);
		for (unsigned int u = 0; u <= YUDI_PICK_GROUP; ++u)
			dp[next][u][0].cost = dp[next][u][1].cost = YUDI_PICK_INF;
		for (unsigned int u = 0; u <= YUDI_PICK_GROUP; ++u) {
			for (unsigned int prev = 0; prev < 2; ++prev) {
				struct yudi_pick_score s = dp[row][u][prev];
				if (s.cost == YUDI_PICK_INF)
					continue;
				yudi_pick_offer(&dp[next][u][0], s.cost, s.mask);
				if (u + units <= YUDI_PICK_GROUP) {
					/* One new island minus joins on both sides. Each
					 * distance term is charged per 2 MiB unit. At most
					 * 32 * 8192, strictly below one extra hole. */
					int delta = 1 - touch - (prev && previous_end == p->pa);
					int near_cost = (int)(((left < right ? left : right) /
							      YUDI_PICK_PAGE) * units);
					yudi_pick_offer(&dp[next][u+units][1],
							s.cost + delta * YUDI_PICK_HOLE + near_cost,
							s.mask | (1ULL << order[i]));
				}
			}
		}
		previous_end = end;
		row = next;
	}
	choice = dp[row][YUDI_PICK_GROUP][0];
	if (dp[row][YUDI_PICK_GROUP][1].cost < choice.cost)
		choice = dp[row][YUDI_PICK_GROUP][1];
	if (choice.cost == YUDI_PICK_INF)
		return 0;
	yudi_copy_live(trial, r);
	trial->gaps = 0;
	trial->span = 0;
	for (unsigned int i = 0; i < n; ++i)
		if ((choice.mask & (1ULL << i)) && yudi_ram_insert(trial, pool[i]))
			return 0;
	if (trial->owned != r->owned + YUDI_UNIT || yudi_ram_finish(trial, boot))
		return 0;
	return choice.mask;
}
