// SPDX-License-Identifier: APSL-2.0
/* Compiled only into the paired k27 VM. No page allocation on the hostcall
 * thread. An ordinary XnuDrm exchange wakes the worker on *demand* only. */
#include <kern/thread_call.h>
#include <kern/clock.h>
#include <linux64/linux64.h>
#include "loan.h"
static void
yudi_peer_call(struct yudi_loan_exchange *q)
{
	linux64_call((enum linux64_call)YUDI_LINUX64_LOAN, q);
}
#include "guest-exchange.h"

static thread_call_t yudi_worker;
static void
yudi_guest_service(thread_call_param_t unused0, thread_call_param_t unused1)
{
	static struct yudi_guest_loan loan;
	static struct yudi_loan_exchange q;
	(void)unused0;
	(void)unused1;
	/* Publish a freshly grabbed batch or confirm a return immediately.
	 * Sleep between observations while the GPU still has a live lease. */
	for (unsigned i = 0; i < 2; ++i) {
		if (!yudi_guest_exchange(&loan, &q))
			return;
		if (q.retry || (loan.count && !q.demand))
			break;
	}
	uint64_t deadline;
	clock_interval_to_deadline(32, NSEC_PER_MSEC, &deadline);
	thread_call_enter_delayed(yudi_worker, deadline);
}

void yudi_guest_loan_kick(void);
void
yudi_guest_loan_kick(void)
{
	thread_call_t call = os_atomic_load(&yudi_worker, acquire);
	if (!call) {
		call = thread_call_allocate_with_options(yudi_guest_service, NULL,
		    THREAD_CALL_PRIORITY_KERNEL, THREAD_CALL_OPTIONS_ONCE);
		if (!call)
			return;
		if (!os_atomic_cmpxchg(&yudi_worker, NULL, call, release)) {
			thread_call_free(call);
			call = os_atomic_load(&yudi_worker, acquire);
		}
	}
	thread_call_enter(call);
}
