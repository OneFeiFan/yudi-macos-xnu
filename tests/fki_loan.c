// SPDX-License-Identifier: APSL-2.0
#include "fki_mock.h"
static struct dma_fence complete = {1}, pending = {0}, failed = {-EIO};

static struct yudi_host_loan host;
static struct yudi_loan_offer offer;

static void pressure(void)
{
	assert(!yudi_guest_lend(&guest, 0, &offer));
	assert(!yudi_guest_lend(&guest, YUDI_LOAN_GROUPS + 1, &offer));
	vm_page_free_count = vm_page_free_target + vm_page_free_reserved;
	assert(!yudi_guest_lend(&guest, 1, &offer) && !next);
	vm_page_free_count = initial_free;
	vm_page_free_wanted_privileged = 1;
	assert(!yudi_guest_lend(&guest, 1, &offer) && !next);
	vm_page_free_wanted_privileged = 0;
	for (fail_at = 0; fail_at < YUDI_LOAN_GROUPS; ++fail_at) {
		assert(!yudi_guest_lend(&guest, YUDI_LOAN_GROUPS, &offer));
		assert(!offer.seq && !offer.count && next == fail_at);
		no_leak();
	}
	fail_at = UINT32_MAX;
	for (pressure_at = 1; pressure_at <= YUDI_LOAN_GROUPS; ++pressure_at) {
		assert(!yudi_guest_lend(&guest, YUDI_LOAN_GROUPS, &offer));
		assert(!offer.seq && next == pressure_at);
		vm_page_free_wanted = 0;
		no_leak();
	}
	pressure_at = UINT32_MAX;
	ppnum_t pn = pages[3].pn;
	pages[3].pn = 0;
	assert(!yudi_guest_lend(&guest, 4, &offer) && !guest.seq);
	pages[3].pn = pn;
	no_leak();
}

static void collect(void)
{
	u64 seq = guest.seq;
	unsigned before = frees, count = guest.count;
	assert(yudi_host_completed(&host) == seq && pins == 1);
	assert(!yudi_guest_collect(&guest, seq + 1));
	assert(yudi_guest_collect(&guest, yudi_host_completed(&host)));
	assert(!yudi_guest_collect(&guest, yudi_host_completed(&host)));
	assert(frees == before + count);
	no_leak();
	assert(!yudi_host_confirm(&host, seq + 1));
	assert(yudi_host_confirm(&host, seq) && !yudi_host_completed(&host) && !pins);
	/* Confirmation lost in transit. Re-send without freeing twice. */
	assert(!yudi_guest_confirmed(&guest, seq + 1));
	assert(!yudi_guest_lend(&guest, 1, &offer));
	assert(yudi_host_confirm(&host, seq) && !pins);
	assert(yudi_guest_confirmed(&guest, seq));
	assert(!yudi_guest_confirmed(&guest, seq));
}
static void rejected(void)
{
	for (int i = 0; i < 6; ++i) {
		assert(yudi_guest_lend(&guest, 2, &offer));
		switch (i) {
		case 0: offer.count = 0; break;
		case 1: offer.count = YUDI_LOAN_GROUPS + 1; break;
		case 2: offer.pa[1] = offer.pa[0]; break;
		case 3: offer.pa[1] += 4096; break;
		case 4: offer.pa[1] = ram.runs[0].pa + ram.runs[0].size; break;
		case 5: inject_failure = true; break;
		}
		assert(yudi_host_submit(&host, &ram, &offer) == (inject_failure ? -ENOMEM : -EINVAL));
		assert(!exports);
		collect();
	}
	inject_failure = false;
}

static void *release_dma(void *unused)
{
	dma.release(dma.slot, dma.seq);
	return unused;
}
static void events(unsigned order)
{
	unsigned n = order < 2 ? YUDI_LOAN_GROUPS : 1;
	assert(yudi_guest_lend(&guest, n, &offer));
	unloading = true;
	assert(yudi_host_submit(&host, &ram, &offer) == -ESHUTDOWN && !pins);
	unloading = false;
	assert(yudi_host_submit(&host, &ram, &offer) == 7 && pins == 1);
	u64 seq = offer.seq;
	assert(yudi_host_submit(&host, &ram, &offer) == -ESTALE);
	dma.release(dma.slot, seq - 1);
	assert(yudi_host_gpu_fence(&host, seq - 1, &complete) == -ESTALE);
	assert(yudi_host_gpu_fence(&host, seq, &pending) == -EAGAIN);
	assert(yudi_host_gpu_fence(&host, seq, NULL) == -EINVAL);
	assert(!yudi_host_completed(&host) && !yudi_host_confirm(&host, seq));
	assert(!yudi_guest_lend(&guest, 1, &offer));
	if (order < 2) {
		if (order)
			release_dma(NULL);
		else
			assert(!yudi_host_gpu_fence(&host, seq, &complete));
		assert(!yudi_guest_collect(&guest, yudi_host_completed(&host)));
		assert(guest.count == n && vm_page_free_count == initial_free - n && pins == 1);
		if (order)
			assert(!yudi_host_gpu_fence(&host, seq, &complete));
		else
			release_dma(NULL);
	} else {
		pthread_t thread;
		assert(!pthread_create(&thread, NULL, release_dma, NULL));
		assert(!yudi_host_gpu_fence(&host, seq, &complete));
		assert(!pthread_join(thread, NULL));
	}
	collect();
	assert(yudi_host_submit(&host, &ram, &offer) == -ESTALE);
}

int main(void)
{
	init_ram();
	pressure();
	rejected();
	for (unsigned i = 0; i < 130; ++i)
		events(i);
	guest.seq = YUDI_LOAN_MAX_SEQ;
	assert(!yudi_guest_lend(&guest, 1, &offer));
	offer.seq = YUDI_LOAN_MAX_SEQ + 1;
	assert(yudi_host_submit(&host, &ram, &offer) == -EINVAL);
	assert(exports == 130);
	/* Last case simulates an error on the actual final fence. In this case
	 * the page must stay isolated even if DMA release already happened. */
	guest.seq = YUDI_LOAN_MAX_SEQ - 1;
	atomic_store(&host.tag, YUDI_LOAN_TAG(guest.seq, YUDI_LOAN_IDLE));
	assert(yudi_guest_lend(&guest, 1, &offer));
	assert(yudi_host_submit(&host, &ram, &offer) == 7);
	release_dma(NULL);
	assert(yudi_host_gpu_fence(&host, offer.seq, &failed) == -EIO);
	assert(yudi_host_gpu_fence(&host, offer.seq, &complete) == -ESTALE);
	release_dma(NULL);
	assert(!yudi_host_completed(&host) && !yudi_host_confirm(&host, offer.seq));
	assert(guest.count == 1 && pins == 1 && pages[0].busy);
	puts("FKI loans OK: 256 grab failures, 256 pressure points, 6 rejects, both orders, "
	     "128 threaded pairs, pins and failed fence quarantine");
}
