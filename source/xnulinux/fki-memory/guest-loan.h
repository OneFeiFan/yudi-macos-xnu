// SPDX-License-Identifier: APSL-2.0
/* Include inside the XNU VM implementation. One serialized, sleepable
 * caller. No VM, map or page-queue locks held by the caller. */
#pragma once
#include "loan.h"

struct yudi_guest_loan {
	uint64_t seq;
	unsigned int count;
	bool confirming;
	vm_page_t pages[YUDI_LOAN_GROUPS];
};

/* Use free, untabled VM pages only. Never remove a mapping or evict a task.
 * Do not fall through the compressor/pageout reserve under contention. */
static bool
yudi_guest_can_lend(unsigned int n)
{
	uint64_t floor = (uint64_t)vm_page_free_target + vm_page_free_reserved;
	return !vm_page_free_wanted && !vm_page_free_wanted_privileged &&
	       vm_page_free_count >= floor + n;
}

static void
yudi_guest_put_pages(struct yudi_guest_loan *loan)
{
	while (loan->count) {
		vm_page_t p = loan->pages[--loan->count];
		loan->pages[loan->count] = VM_PAGE_NULL;
		vm_page_zero_fill(p);
		VM_PAGE_FREE(p);
	}
}

/* The offer lives in kernel memory separate from the loan. No page is
 * published until the whole batch succeeds. On success the sole permitted
 * free path is a matching acknowledgment from the host, even after timeout. */
static bool
yudi_guest_lend(struct yudi_guest_loan *loan, unsigned int n,
    struct yudi_loan_offer *offer)
{
	if (loan->count || loan->confirming || !n || n > YUDI_LOAN_GROUPS || loan->seq >= YUDI_LOAN_MAX_SEQ ||
	    PAGE_SIZE != YUDI_LOAN_PAGE) {
		return false;
	}
	*offer = (struct yudi_loan_offer){ 0 };
	for (unsigned int i = 0; i < n; i++) {
		if (!yudi_guest_can_lend(n - i)) {
			goto unwind;
		}
		vm_page_t p = vm_page_grab_options(VM_PAGE_GRAB_NOPAGEWAIT | VM_PAGE_GRAB_ZERO_FILL);
		if (!p) {
			goto unwind;
		}
		loan->pages[loan->count++] = p;
		ppnum_t pn = VM_PAGE_GET_PHYS_PAGE(p);
		if (!pmap_valid_page(pn)) {
			goto unwind;
		}
		offer->pa[i] = (uint64_t)pn * YUDI_LOAN_PAGE;
	}
	if (!yudi_guest_can_lend(0)) {
		goto unwind;
	}
	offer->count = n;
	offer->seq = ++loan->seq;
	return true;
unwind:
	yudi_guest_put_pages(loan);
	*offer = (struct yudi_loan_offer){ 0 };
	return false;
}

static bool
yudi_guest_collect(struct yudi_guest_loan *loan, uint64_t completed_seq)
{
	if (!loan->count || !completed_seq || completed_seq != loan->seq) {
		return false;
	}
	yudi_guest_put_pages(loan);
	loan->confirming = true;
	return true;
}

static bool
yudi_guest_confirmed(struct yudi_guest_loan *loan, uint64_t seq)
{
	if (!loan->confirming || seq != loan->seq) {
		return false;
	}
	loan->confirming = false;
	return true;
}
