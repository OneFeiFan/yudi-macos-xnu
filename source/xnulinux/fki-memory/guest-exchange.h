// SPDX-License-Identifier: APSL-2.0
#pragma once
#include "guest-loan.h"

/* No half-filled offers are visible. Retry only on the current XNU session's
 * single worker. Both a lost completion and a lost confirmation are replayable. */
static bool
yudi_guest_exchange(struct yudi_guest_loan *loan, struct yudi_loan_exchange *q)
{
	q->ack = loan->confirming ? loan->seq : 0;
	q->completed = q->confirmed = 0;
	q->pressure = !yudi_guest_can_lend(0);
	q->demand = 0;
	q->retry = 1;
	yudi_peer_call(q);
	if (q->halted)
		return false;
	if (q->retry)
		return true;
	q->declined = 0;
	if (q->confirmed && yudi_guest_confirmed(loan, q->confirmed))
		return false;
	if (q->completed && yudi_guest_collect(loan, q->completed)) {
		q->offer = (struct yudi_loan_offer){0};
		return true;
	}
	if (!loan->confirming && !loan->count && q->demand) {
		q->declined = !yudi_guest_lend(loan, q->demand, &q->offer);
		return true;
	}
	return loan->count || loan->confirming;
}
