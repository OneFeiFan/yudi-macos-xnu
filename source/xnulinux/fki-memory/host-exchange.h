// SPDX-License-Identifier: APSL-2.0
/* One lease per XNU instance. The session lock serializes userspace,
 * file release and the VM worker. The dma-buf destructor never takes it. */
#pragma once
#include "host-loan.h"

#define YUDI_IN_FLIGHT 32u
#define YUDI_LOAN_TAKE _IO('X', 21)
#define YUDI_LOAN_BEGIN _IO('X', 22)
#define YUDI_LOAN_FENCE _IO('X', 23)
#define YUDI_LOAN_ABANDON _IO('X', 24)
#define YUDI_ALREADY_COMPLETED 0xffffffffU

struct yudi_pending {
	unsigned int ticket;
	struct dma_fence *fence;
};
struct yudi_session {
	struct yudi_host_loan slot;
	struct yudi_loan_offer offer;
	struct yudi_pending jobs[YUDI_IN_FLIGHT];
	void *owner;
	unsigned int serial, demand;
	bool issued, failed;
	unsigned long expires;
};

/* All ordinary IOSurface exports enter with the same outer mutex.
 * Keep this exclusion even after dma-buf release until XNU confirms. */
static bool yudi_loan_overlaps(struct yudi_session *s, const u64 *groups, unsigned int count)
{
	unsigned int i, j;
	for (i = 0; i < s->offer.count; i++)
		for (j = 0; j < count; j++)
			if (s->offer.pa[i] == groups[j])
				return true;
	return false;
}

static void yudi_drain(struct yudi_session *s)
{
	unsigned int i;
	bool waiting = false;
	if (!s->issued)
		return;
	for (i = 0; i < YUDI_IN_FLIGHT; ++i) {
		struct yudi_pending *j = &s->jobs[i];
		int status;
		if (!j->ticket)
			continue;
		if (!j->fence) {
			if (!s->owner)
				s->failed = true; /* renderer died inside a submit */
			waiting = true;
			continue;
		}
		status = dma_fence_get_status(j->fence);
		if (!status) {
			waiting = true;
			continue;
		}
		if (status < 0)
			s->failed = true;
		dma_fence_put(j->fence);
		*j = (struct yudi_pending){0};
	}
	if (!s->owner && (!waiting || s->failed))
		yudi_loan_event(&s->slot, s->offer.seq, YUDI_WAIT_GPU, s->failed);
}

/* A successful BEGIN is recorded before entering M2V. A lost worker,
 * invalid fd or unexpected receipt cannot silently lower the count. */
static int yudi_track(struct yudi_session *s, void *owner, unsigned int cmd, u64 arg)
{
	unsigned int i;
	if (!owner || s->owner != owner)
		return -ESTALE;
	if (cmd == YUDI_LOAN_ABANDON)
		s->failed = true;
	yudi_drain(s);
	if (s->failed)
		return -EIO;
	if (cmd == YUDI_LOAN_BEGIN) {
		if (s->serial < 0x7fffffffU)
			for (i = 0; i < YUDI_IN_FLIGHT; ++i)
				if (!s->jobs[i].ticket)
					return s->jobs[i].ticket = ++s->serial;
		s->failed = true;
		return -ENOSPC;
	}
	if (cmd != YUDI_LOAN_FENCE)
		return -ENOTTY;
	for (i = 0; i < YUDI_IN_FLIGHT; ++i) {
		struct yudi_pending *j = &s->jobs[i];
		unsigned int fd = arg;
		if (!j->ticket || j->ticket != arg >> 32 || j->fence)
			continue;
		/* Vulkan's already-signalled sentinel is allowed only from the
		 * pinned privileged renderer after M2V reports Completed. */
		if (fd == YUDI_ALREADY_COMPLETED) {
			j->ticket = 0;
			return 0;
		}
		j->fence = sync_file_get_fence(fd);
		if (!j->fence) {
			s->failed = true;
			return -EBADF;
		}
		return 0;
	}
	return -ESTALE;
}

static void yudi_close_loan(struct yudi_session *s, void *owner)
{
	if (owner && s->owner == owner) {
		s->owner = NULL;
		yudi_drain(s);
	}
}

static int yudi_take(struct yudi_session *s, const struct yudi_ram *ram,
		     void *owner, unsigned long pages)
{
	int fd;
	if (!owner || !pages || pages > YUDI_LOAN_GROUPS)
		return -EINVAL;
	if (s->issued)
		return -EBUSY;
	if (!s->offer.seq) {
		if (!s->demand)
			WRITE_ONCE(s->demand, pages);
		return -EAGAIN;
	}
	if (pages != s->offer.count || time_after_eq(jiffies, s->expires))
		return -EAGAIN;
	if (yudi_older_borrower(s->offer.pa, pages))
		return -EBUSY;
	fd = yudi_host_submit(&s->slot, ram, &s->offer);
	if (fd >= 0) {
		s->issued = true;
		s->owner = owner;
	} else if (yudi_host_completed(&s->slot)) {
		s->issued = true;
	}
	return fd;
}

static void yudi_forget_fences(struct yudi_session *s)
{
	unsigned int i;
	for (i = 0; i < YUDI_IN_FLIGHT; ++i) {
		if (s->jobs[i].fence)
			dma_fence_put(s->jobs[i].fence);
		s->jobs[i] = (struct yudi_pending){0};
	}
}

/* The guest retains all pages until the exact ack. A staged offer which
 * has never been exported can be cancelled without a fake GPU fence. */
static void yudi_exchange(struct yudi_session *s, struct yudi_loan_exchange *q)
{
	struct yudi_loan_offer *o = &q->offer;
	u64 seq = s->offer.seq;
	q->retry = 0;
	if (q->ack) {
		if (seq && seq != q->ack)
			return;
		if (yudi_host_confirm(&s->slot, q->ack)) {
			s->issued = false;
			s->serial = 0;
			s->offer = (struct yudi_loan_offer){0};
			q->confirmed = q->ack;
		}
		return;
	}
	if (!seq) {
		if (q->declined)
			WRITE_ONCE(s->demand, 0);
		if (!o->seq) {
			q->demand = s->demand;
			return;
		}
		if (o->count != s->demand || !o->count || o->count > YUDI_LOAN_GROUPS ||
		    o->seq > YUDI_LOAN_MAX_SEQ ||
		    atomic64_read_acquire(&s->slot.tag) != YUDI_LOAN_TAG(o->seq - 1, YUDI_LOAN_IDLE))
			return;
		s->offer = *o;
		seq = o->seq;
		s->expires = jiffies + HZ;
		WRITE_ONCE(s->demand, 0);
	}
	if (seq != o->seq)
		return;
	if (!s->issued && (q->pressure || time_after_eq(jiffies, s->expires)) &&
	    !yudi_older_borrower(s->offer.pa, s->offer.count)) {
		u64 idle = YUDI_LOAN_TAG(seq - 1, YUDI_LOAN_IDLE);
		if (try_module_get(THIS_MODULE)) {
			if (atomic64_cmpxchg(&s->slot.tag, idle, YUDI_LOAN_TAG(seq, YUDI_LOAN_DONE)) == idle)
				s->issued = true;
			else
				module_put(THIS_MODULE);
		}
	}
	yudi_drain(s);
	if (!s->owner && s->failed) {
		/* The batch cannot be consumed. Do not leave a timer or refs on
		 * pending fences once the reservation has been quarantined. */
		yudi_forget_fences(s);
		q->halted = 1;
	}
	q->completed = yudi_host_completed(&s->slot);
}

/* Only after every guest CPU has returned and been joined. No XNU can
 * consume an ACK then. Drop the module pin only after the same two gates
 * as normal collection. A late fd close can drain a stopped session. */
static bool yudi_stopped_drain(struct yudi_session *s)
{
	u64 done;
	if (!s->issued)
		return false;
	yudi_drain(s);
	if (s->failed) {
		yudi_forget_fences(s);
		return false;
	}
	done = yudi_host_completed(&s->slot);
	if (!done || !yudi_host_confirm(&s->slot, done))
		return true;
	s->issued = false;
	s->offer = (struct yudi_loan_offer){0};
	return false;
}
