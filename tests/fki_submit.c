// SPDX-License-Identifier: APSL-2.0
/* Kernel IO and clock stand-ins. Both sides use the same production handlers. */
#include "fki_mock.h"
#include <sys/ioctl.h>
#include <unistd.h>
#include <sys/wait.h>
#define WRITE_ONCE(a, b) ((a) = (b))
#define HZ 100
#define time_after_eq(a, b) ((long)((a) - (b)) >= 0)
static unsigned long jiffies;
static unsigned fence_refs;
static struct dma_fence fences[4];
static struct dma_fence *sync_file_get_fence(unsigned int fd)
{
	if (fd >= 4)
		return NULL;
	++fence_refs;
	return &fences[fd];
}
static void dma_fence_put(struct dma_fence *f)
{
	assert(f >= fences && f < fences + 4 && fence_refs);
	--fence_refs;
}
static bool overlap;
static bool yudi_older_borrower(const u64 *pa, unsigned n)
{
	assert(pa[0] && n);
	return overlap;
}
#include "host-exchange.h"
static struct yudi_session session;
static struct yudi_loan_exchange q;
static bool lose_confirm, busy;
static void yudi_peer_call(struct yudi_loan_exchange *msg)
{
	if (busy)
		return;
	yudi_exchange(&session, msg);
	if (lose_confirm && msg->confirmed) {
		msg->confirmed = 0;
		msg->retry = 1;
		lose_confirm = false;
	}
}
#include "guest-exchange.h"

static int client, stranger;
static bool tick(void) { return yudi_guest_exchange(&guest, &q); }
static void stage(void)
{
	assert(yudi_take(&session, &ram, &client, 3) == -EAGAIN);
	assert(tick() && guest.count == 3);
	assert(yudi_take(&session, &ram, &stranger, 4) == -EAGAIN);
	assert(tick() && session.offer.seq == guest.seq);
	assert(yudi_loan_overlaps(&session, &q.offer.pa[2], 1));
	u64 other = ram.runs[1].pa;
	assert(!yudi_loan_overlaps(&session, &other, 1));
}
static void issue(void)
{
	stage();
	overlap = true;
	assert(yudi_take(&session, &ram, &client, 3) == -EBUSY);
	overlap = false;
	assert(yudi_take(&session, &ram, &client, 3) == 7 && pins == 1);
	assert(yudi_take(&session, &ram, &client, 3) == -EBUSY);
}
static void finish(void)
{
	assert(tick() && guest.confirming && !guest.count);
	assert(!tick() && !guest.confirming && !pins && !fence_refs);
	no_leak();
}
static u64 begin(void)
{
	int id = yudi_track(&session, &client, YUDI_LOAN_BEGIN, 0);
	assert(id > 0);
	return (u64)id << 32;
}
static void receipt(u64 ticket, unsigned fd)
{
	assert(!yudi_track(&session, &client, YUDI_LOAN_FENCE, ticket | fd));
}
static void interrupted(int fault)
{
	issue();
	u64 id = begin();
	switch (fault) {
	case 0: break; /* death before publishing fence */
	case 1: receipt(id, 2); fences[2].status = -EIO; break;
	case 2: assert(yudi_track(&session, &client, YUDI_LOAN_FENCE, id | 50) == -EBADF); break;
	case 3:
		for (unsigned i = 1; i < YUDI_IN_FLIGHT; i++)
			begin();
		assert(yudi_track(&session, &client, YUDI_LOAN_BEGIN, 0) == -ENOSPC);
		break;
	case 4: assert(yudi_track(&session, &client, YUDI_LOAN_ABANDON, 0) == -EIO); break;
	}
	yudi_close_loan(&session, &client);
	dma.release(dma.slot, dma.seq);
	assert(!tick() && q.halted && guest.count == 3 && pins && !fence_refs);
	assert(yudi_take(&session, &ram, &stranger, 3) == -EBUSY);
	assert(yudi_track(&session, &client, YUDI_LOAN_FENCE, id | 1) == -ESTALE);
	assert(!yudi_host_completed(&session.slot));
}
int main(void)
{
	_Static_assert(YUDI_LOAN_TAKE == 0x5815 && YUDI_LOAN_BEGIN == 0x5816 &&
	               YUDI_LOAN_FENCE == 0x5817 && YUDI_LOAN_ABANDON == 0x5818, "renderer ABI");
	init_ram();
	/* A stopped guest cannot deliver another offer or ACK. An offer alone
	 * is visible in fki_loan_status even though it has no exported fd, no
	 * work and no module pin. A taken offer must have a pin. Test each
	 * state in a separate process so it cannot affect subsequent cases. */
	for (int take = 0; take <= 1; ++take) {
		pid_t child = fork();
		assert(child >= 0);
		if (!child) {
			fail_at = UINT32_MAX;
			assert(yudi_take(&session, &ram, &client, 1) == -EAGAIN);
			assert(tick() && tick());
			assert(session.offer.seq == 1 && session.offer.count == 1);
			assert(!session.issued && !session.owner && !exports && !pins && !fence_refs);
			if (take) {
				assert(yudi_take(&session, &ram, &client, 1) == 7);
				assert(session.issued && session.owner && pins == 1 && exports == 1);
				assert(yudi_stopped_drain(&session) && pins);
			} else {
				assert(!yudi_stopped_drain(&session));
				assert(session.offer.seq == 1 && session.offer.count == 1);
				assert(!session.failed && !session.owner && !exports && !pins && !fence_refs);
			}
			_exit(0);
		}
		int status;
		assert(waitpid(child, &status, 0) == child && WIFEXITED(status) && !WEXITSTATUS(status));
	}
	puts("FKI stopped offer OK: staged retains seq/count without pin; issued blocks release");
	/* Partial acquisition, no provisioning leak or phantom export. */
	fail_at = 1;
	assert(yudi_take(&session, &ram, &client, 3) == -EAGAIN);
	assert(tick() && !tick() && !session.demand && !exports);
	no_leak();
	fail_at = UINT32_MAX;
	stage();
	jiffies += HZ;
	assert(yudi_take(&session, &ram, &client, 3) == -EAGAIN);
	finish();
	stage();
	vm_page_free_wanted = 1;
	finish();
	vm_page_free_wanted = 0;
	stage();
	inject_failure = true;
	assert(yudi_take(&session, &ram, &client, 3) == -ENOMEM);
	inject_failure = false;
	finish();

	/* Owner died. Two queues keep the lease pinned in reverse order. */
	issue();
	assert(yudi_track(&session, &stranger, YUDI_LOAN_BEGIN, 0) == -ESTALE);
	u64 a = begin(), b = begin();
	receipt(b, 1);
	receipt(a, 0);
	assert(yudi_track(&session, &client, YUDI_LOAN_FENCE, a) == -ESTALE);
	dma.release(dma.slot, dma.seq);
	yudi_close_loan(&session, &client);
	fences[1].status = 1;
	assert(tick() && guest.count == 3 && fence_refs == 1);
	fences[0].status = 1;
	busy = true;
	assert(tick() && guest.count == 3);
	busy = false;
	assert(tick() && guest.confirming);
	lose_confirm = true;
	assert(tick() && !pins && guest.confirming);
	assert(!tick() && !pins && !fence_refs);
	no_leak();
	/* New renderer, old result, already-completed command. DMA still mapped. */
	issue();
	dma.release(dma.slot, dma.seq - 1);
	receipt(begin(), YUDI_ALREADY_COMPLETED);
	yudi_close_loan(&session, &client);
	assert(tick() && guest.count == 3);
	dma.release(dma.slot, dma.seq);
	finish();
	issue();
	yudi_close_loan(&session, &client); /* never submitted */
	dma.release(dma.slot, dma.seq);
	finish();

	/* A stopped XNU cannot consume receipts. Even after all CPUs join,
	 * never unpin until both GPU and DMA retire. Model separately. */
	for (int i = 0; i < 7; ++i) {
		/* Each fault is a distinct modelled boot. No live slot is reset. */
		pid_t child = fork();
		assert(child >= 0);
		if (!child) {
			if (i < 5)
				interrupted(i);
			else {
				issue();
				receipt(begin(), 3);
				assert(yudi_stopped_drain(&session) && pins);
				yudi_close_loan(&session, &client);
				assert(yudi_stopped_drain(&session) && pins);
				fences[3].status = i == 5 ? 1 : -EIO;
				if (i == 5)
					assert(yudi_stopped_drain(&session) && pins);
				dma.release(dma.slot, dma.seq);
				assert(!yudi_stopped_drain(&session) && !fence_refs);
				assert(pins == (unsigned)(i == 6));
			}
			_exit(0);
		}
		int status;
		assert(waitpid(child, &status, 0) == child && WIFEXITED(status) && !WEXITSTATUS(status));
	}
	puts("FKI live exchange OK: expiry, pressure, export rollback, overlap, close, two queues, "
	     "lost ack, new lease, five quarantines, shutdown + failed shutdown fence");
}
