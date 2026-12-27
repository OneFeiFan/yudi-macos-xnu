// SPDX-License-Identifier: APSL-2.0
#include <linux/sync_file.h>
#include <linux/jiffies.h>
#include <linux/workqueue.h>
extern bool yudi_older_borrower(const u64 *, unsigned int);
#include "host-exchange.h"

static bool fki_loan;
module_param(fki_loan, bool, 0444);
static DEFINE_MUTEX(loan_mutex);
static struct yudi_session fki_session;
static bool loan_stopped;
static u64 loan_taken, loan_bytes, loan_started, loan_sync, loan_terminal, loan_returned;
static void yudi_stopped_work(struct work_struct *unused);
static DECLARE_DELAYED_WORK(loan_cleanup, yudi_stopped_work);

static void yudi_stopped_work(struct work_struct *unused)
{
	mutex_lock(&loan_mutex);
	if (yudi_stopped_drain(&fki_session))
		schedule_delayed_work(&loan_cleanup, HZ / 4);
	mutex_unlock(&loan_mutex);
}

static void yudi_guest_joined(void)
{
	if (!fki_loan)
		return;
	for (int cpu = 1; cpu < cpus; cpu++)
		if (READ_ONCE(cpu_running[cpu]))
			return;
	mutex_lock(&loan_mutex);
	loan_stopped = true;
	if (fki_session.issued)
		schedule_delayed_work(&loan_cleanup, 0);
	mutex_unlock(&loan_mutex);
}

static int yudi_loan_info(char *buf, const struct kernel_param *kp)
{
	struct yudi_session *s = &fki_session;
	int n;
	mutex_lock(&loan_mutex);
	n = scnprintf(buf, PAGE_SIZE,
		"enabled=%u stopped=%u seq=%llu pages=%llu owner=%u wait_mask=%llu "
		"failed=%u grants=%llu bytes=%llu begins=%llu sync_fd=%llu completed=%llu returned=%llu\n",
		fki_loan, loan_stopped, s->offer.seq, s->offer.count, !!s->owner,
		(u64)atomic64_read_acquire(&s->slot.tag) & (YUDI_WAIT_DMA | YUDI_WAIT_GPU),
		s->failed, loan_taken, loan_bytes, loan_started, loan_sync, loan_terminal, loan_returned);
	mutex_unlock(&loan_mutex);
	return n;
}
static const struct kernel_param_ops loan_info_ops = { .get = yudi_loan_info };
module_param_cb(fki_loan_status, &loan_info_ops, NULL, 0400);

static void yudi_peer_exchange(struct yudi_loan_exchange *q)
{
	if (q && fki_loan && mutex_trylock(&loan_mutex)) {
		bool had_lease = fki_session.issued && fki_session.offer.seq;
		yudi_exchange(&fki_session, q);
		if (had_lease && q->confirmed && loan_returned < loan_taken)
			loan_returned++;
		mutex_unlock(&loan_mutex);
	}
}

static long yudi_renderer_call(struct file *file, unsigned int cmd, unsigned long arg)
{
	int ret;
	if (!fki_loan || !capable(CAP_SYS_ADMIN))
		return -EPERM;
	mutex_lock(&loan_mutex);
	if (cmd == YUDI_LOAN_TAKE) {
		ret = loan_stopped || READ_ONCE(stop_run) ? -ESHUTDOWN :
			yudi_take(&fki_session, &guest_ram, file, arg);
		if (ret >= 0) {
			loan_taken++;
			loan_bytes += arg * YUDI_LOAN_PAGE;
		}
	} else {
		ret = yudi_track(&fki_session, file, cmd, arg);
		if (cmd == YUDI_LOAN_BEGIN && ret > 0)
			loan_started++;
		if (cmd == YUDI_LOAN_FENCE && !ret) {
			if ((unsigned int)arg == YUDI_ALREADY_COMPLETED)
				loan_terminal++;
			else
				loan_sync++;
		}
	}
	mutex_unlock(&loan_mutex);
	return ret;
}
