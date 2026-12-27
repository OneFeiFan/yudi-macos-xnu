// SPDX-License-Identifier: APSL-2.0
/* Inside the split xnu.ko only. The coordinator never takes a PA list
 * from userspace. submit() receives a stable, private kernel snapshot;
 * the exporter may retain the callback, never the snapshot. */
#pragma once
#include "loan.h"
#ifdef __KERNEL__
#include <linux/dma-fence.h>
extern int yudi_export_guest_loan(struct module *owner, u64 base, u64 length,
				  const u64 *groups, unsigned int count,
				  void (*released)(void *, u64), void *slot, u64 seq);
#endif
enum yudi_loan_state {
	YUDI_LOAN_IDLE = 0, YUDI_LOAN_DONE = 1, YUDI_WAIT_DMA = 2, YUDI_WAIT_GPU = 4,
	YUDI_LOAN_ACTIVE = YUDI_LOAN_DONE | YUDI_WAIT_DMA | YUDI_WAIT_GPU,
	/* No DONE bit. Late notifications cannot make this an idle slot. */
	YUDI_LOAN_FAULT = YUDI_WAIT_DMA | YUDI_WAIT_GPU
};
#define YUDI_LOAN_TAG(seq, state) (((seq) << 3) | (state))

struct yudi_host_loan {
	atomic64_t tag; /* zero for a new session, never reset on a client CLOSE */
};

/* The final DMA-BUF release and the last GPU fence can arrive in either
 * order. A timeout or a renderer exit must never impersonate either one. */
static bool yudi_loan_event(struct yudi_host_loan *slot, u64 seq, u64 wait, bool failed)
{
	u64 tag = atomic64_read_acquire(&slot->tag);
	while ((tag >> 3) == seq && (tag & YUDI_LOAN_DONE) && (tag & wait)) {
		u64 next = failed ? YUDI_LOAN_TAG(seq, YUDI_LOAN_FAULT) : tag & ~wait;
		u64 old = atomic64_cmpxchg(&slot->tag, tag, next);
		if (old == tag)
			return true;
		tag = old;
	}
	return false;
}

static void yudi_host_dma_released(void *opaque, u64 seq)
{
	yudi_loan_event(opaque, seq, YUDI_WAIT_DMA, false);
}

/* The kernel caller must close submissions and hold a reference to the
 * final fence covering every queue using this seq. Never pass an arbitrary
 * userspace fence. Query on retirement; no polling loop or blocking wait.
 * A missing or failed fence leaves the reservation pinned. */
static inline int yudi_host_gpu_fence(struct yudi_host_loan *slot, u64 seq, struct dma_fence *last)
{
	int status;
	if (!last || !seq || seq > YUDI_LOAN_MAX_SEQ)
		return -EINVAL;
	status = dma_fence_get_status(last);
	if (!status)
		return -EAGAIN;
	if (!yudi_loan_event(slot, seq, YUDI_WAIT_GPU, status < 0))
		return -ESTALE;
	return status < 0 ? status : 0;
}

/* Caller holds a separate live reference while entering these routines.
 * The slot must outlive its outstanding offer (module static storage).
 * Keep the FKI allocations pinned even if the fd goes away before the GPU
 * fence, or if the final acknowledgment has to be delivered again. */
static int yudi_host_submit(struct yudi_host_loan *slot, const struct yudi_ram *ram,
			    const struct yudi_loan_offer *offer)
{
	u64 seq = offer->seq;
	unsigned int i, j;
	int result = -EINVAL;
	if (!seq || seq > YUDI_LOAN_MAX_SEQ)
		return -EINVAL;
	u64 idle = YUDI_LOAN_TAG(seq - 1, YUDI_LOAN_IDLE);
	if (!try_module_get(THIS_MODULE))
		return -ESHUTDOWN;
	if (atomic64_cmpxchg(&slot->tag, idle, YUDI_LOAN_TAG(seq, YUDI_LOAN_ACTIVE)) != idle) {
		module_put(THIS_MODULE);
		return -ESTALE;
	}
	if (!offer->count || offer->count > YUDI_LOAN_GROUPS)
		goto reject;
	for (i = 0; i < offer->count; ++i) {
		u64 pa = offer->pa[i];
		if ((pa & (YUDI_LOAN_PAGE - 1)) || !yudi_ram_va(ram, pa, YUDI_LOAN_PAGE))
			goto reject;
		for (j = 0; j < i; ++j)
			if (pa == offer->pa[j])
				goto reject;
	}
	result = yudi_export_guest_loan(THIS_MODULE, ram->runs[0].pa, ram->span, offer->pa,
					offer->count, yudi_host_dma_released, slot, seq);
	if (result >= 0)
		return result;
reject:
	/* No file or GPU binding was published on this error. */
	yudi_loan_event(slot, seq, YUDI_WAIT_DMA | YUDI_WAIT_GPU, false);
	return result;
}

/* An acknowledgement can be delivered repeatedly until the guest has
 * actually returned its pages. Only then may it confirm receipt. */
static u64 yudi_host_completed(struct yudi_host_loan *slot)
{
	u64 tag = atomic64_read_acquire(&slot->tag);
	return (tag & 7) == YUDI_LOAN_DONE ? tag >> 3 : 0;
}

static bool yudi_host_confirm(struct yudi_host_loan *slot, u64 seq)
{
	if (!seq || seq > YUDI_LOAN_MAX_SEQ)
		return false;
	u64 done = YUDI_LOAN_TAG(seq, YUDI_LOAN_DONE);
	u64 idle = YUDI_LOAN_TAG(seq, YUDI_LOAN_IDLE);
	u64 old = atomic64_cmpxchg(&slot->tag, done, idle);
	if (old == done)
		module_put(THIS_MODULE);
	return old == done || old == idle;
}
