// SPDX-License-Identifier: GPL-2.0-only
/*
 * Export scatter/gather DMA-BUFs made of ordinary 16 KiB allocations.
 * Each chunk fits one XNU page. The full buffer need not be contiguous.
 */
#include <linux/dma-buf.h>
#include <linux/dma-heap.h>
#include <linux/dma-mapping.h>
#include <linux/err.h>
#include <linux/file.h>
#include <linux/highmem.h>
#include <linux/jiffies.h>
#include <linux/sysfs.h>
#include <linux/miscdevice.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/printk.h>
#include <linux/scatterlist.h>
#include <linux/sched/signal.h>
#include <linux/shrinker.h>
#include <linux/spinlock.h>
#include <linux/sizes.h>
#include <linux/slab.h>
#include <linux/uaccess.h>
#include <linux/vmalloc.h>
#include <linux/wait.h>
#include <linux/workqueue.h>
#include <asm/cacheflush.h>
#include "yudi_dma16_ioctl.h"

#define GROUP_ORDER 2
#define GROUP_BYTES SZ_16K
#define GROUP_PAGES (1U << GROUP_ORDER)
#define MAX_BUFFER SZ_64M
#define VIDEO_TAG_BYTES (28 * SZ_1M)
#define VIDEO_TAG_BYTES_EXACT (1689U * GROUP_BYTES)
#define MAX_SCANOUT_FLOOR_MIB 32
#define MAX_IDLE_CACHE_MIB 64
#define IDLE_LOW_GROUPS (SZ_512K / GROUP_BYTES)
#define IDLE_HIGH_GROUPS (SZ_1M / GROUP_BYTES)
#define PRESSURE_INTERVAL_MS 250
#define FAST_FLOOR_GROUPS (SZ_4M / GROUP_BYTES)
#define FAST_FLOOR_HOLD_MS 500
#define RETURN_DEMAND_GROUPS (SZ_4M / GROUP_BYTES)
#define RETURN_DEMAND_MS 200
#define RECLAIM_BURST_GROUPS 8
#define RECLAIM_BURST_MS 20
#define RECLAIM_COOLDOWN_MS 250
#define REFILL_BATCH_GROUPS (SZ_1M / GROUP_BYTES)
#define REFILL_BATCH_LIMIT 16
#define REFILL_RAMP_MAX_GROUPS (SZ_4M / GROUP_BYTES)
#define REFILL_ACCEPT_LIMIT (REFILL_BATCH_LIMIT * REFILL_BATCH_GROUPS)
#define REFILL_ADMISSION_HISTORY_MS 200
#define REFILL_ADMISSION_HEADROOM_GROUPS (SZ_4M / GROUP_BYTES)
#define REFILL_EMPTY_LIMIT 2
#define REFILL_START_MS 20
#define REFILL_RETRY_MS 50
#define GROUP_WAIT_MS 120
#define GROUP_RECHECK_MS 10
#define REFILL_RECLAIM_COOLDOWN_MS 250
#define DENIAL_RECOVERY_MS (REFILL_RECLAIM_COOLDOWN_MS + REFILL_RETRY_MS)

static unsigned int budget_mib = 1568;
static unsigned int scanout_budget_mib = 32;
/* B13 uses dma_heap/system for both data and control. Only the display
 * bridge and XNU's borrowed page export need this module. Keep the legacy
 * build for existing kits that still use the general allocation ioctl. */
#ifdef YUDI_SCANOUT_ONLY
MODULE_INFO(yudi_profile, "b13");
static const unsigned int recycle_mib;
#else
static unsigned int recycle_mib = 16;
#endif
static bool normal_group_retry;
static bool normal_reclaim_burst;
static bool normal_group_wait;
module_param(budget_mib, uint, 0444);
MODULE_PARM_DESC(budget_mib, "Total active DMA-BUF budget shared by all classes (MiB)");
module_param(scanout_budget_mib, uint, 0444);
MODULE_PARM_DESC(scanout_budget_mib, "Logical floor protected for scanout within the shared budget (MiB)");
#ifndef YUDI_SCANOUT_ONLY
module_param(recycle_mib, uint, 0444);
MODULE_PARM_DESC(recycle_mib, "Maximum shared, reclaimable idle page-group cache (MiB)");
module_param(normal_group_retry, bool, 0644);
MODULE_PARM_DESC(normal_group_retry, "Allow rate-limited reclaim for failed normal and video 16 KiB groups");
module_param(normal_reclaim_burst, bool, 0644);
MODULE_PARM_DESC(normal_reclaim_burst, "Allow a short reclaim burst for normal and video buffers at least 4 MiB");
module_param(normal_group_wait, bool, 0644);
MODULE_PARM_DESC(normal_group_wait, "Let normal buffers from 1 to 8 MiB wait briefly for page groups");

#endif

static atomic64_t yudi_pressure_epoch;
static DEFINE_SPINLOCK(yudi_pressure_lock);
static unsigned long yudi_next_pressure;
static bool yudi_pressure_pending;

static void yudi_notify_pressure(struct work_struct *work)
{
	unsigned long flags;

	spin_lock_irqsave(&yudi_pressure_lock, flags);
	yudi_pressure_pending = false;
	yudi_next_pressure = jiffies + msecs_to_jiffies(PRESSURE_INTERVAL_MS);
	atomic64_inc(&yudi_pressure_epoch);
	spin_unlock_irqrestore(&yudi_pressure_lock, flags);
#ifdef CONFIG_SYSFS
	sysfs_notify(&THIS_MODULE->mkobj.kobj, "parameters", "pressure_epoch");
#endif
}

static DECLARE_WORK(yudi_pressure_work, yudi_notify_pressure);

static void yudi_request_pressure(void)
{
	unsigned long flags;
	bool queue = false;

	spin_lock_irqsave(&yudi_pressure_lock, flags);
	if (!yudi_pressure_pending &&
	    (!yudi_next_pressure || time_after_eq(jiffies, yudi_next_pressure))) {
		yudi_pressure_pending = true;
		queue = true;
	}
	spin_unlock_irqrestore(&yudi_pressure_lock, flags);
	if (queue)
		schedule_work(&yudi_pressure_work);
}

static int yudi_pressure_get(char *out, const struct kernel_param *parameter)
{
	return scnprintf(out, PAGE_SIZE, "%llu\n",
			 (unsigned long long)atomic64_read(&yudi_pressure_epoch));
}

static const struct kernel_param_ops yudi_pressure_ops = {
	.get = yudi_pressure_get,
};
module_param_cb(pressure_epoch, &yudi_pressure_ops, NULL, 0444);
MODULE_PARM_DESC(pressure_epoch, "Monotonic DMA-BUF admission or page-group pressure generation");

static DEFINE_SPINLOCK(yudi_recycle_lock);
static struct page **yudi_recycled_groups;
static unsigned int yudi_recycle_cap;
static unsigned int yudi_recycle_count;
static bool yudi_idle_stock_low;
static unsigned long yudi_recycle_suppress_until;
/* Protected by yudi_recycle_lock. No separate inventory. */
static unsigned long yudi_fast_floor_until;
static bool yudi_fast_floor_active;
static atomic_long_t yudi_recycle_hits;
static atomic_long_t yudi_recycle_reclaimed;
static atomic_long_t yudi_owner_return_full_groups;
static atomic_long_t yudi_owner_return_suppressed_groups;
static atomic_long_t yudi_owner_return_demand_groups;
/* Credited shortages share the recycle lock. There is no separate inventory. */
static unsigned int yudi_return_demand_groups;
static unsigned long yudi_return_demand_until;
static DEFINE_MUTEX(yudi_normal_retry_lock);
static unsigned long yudi_next_normal_retry;
static atomic_long_t yudi_normal_retry_attempts;
static atomic_long_t yudi_normal_retry_successes;
static atomic_long_t yudi_reclaim_burst_sessions;
static atomic_long_t yudi_reclaim_burst_groups;
/* Refill state shares the idle list lock, including shrinker cancellation. */
static unsigned int yudi_refill_target;
static unsigned int yudi_refill_batches_left;
static unsigned int yudi_refill_empty_batches;
static unsigned int yudi_refill_batch_groups;
static unsigned int yudi_refill_groups_left;
static bool yudi_refill_admission_active;
static unsigned long yudi_refill_admission_until;
static unsigned long yudi_next_refill;
static unsigned long yudi_next_refill_reclaim;
static bool yudi_refill_active;
static bool yudi_refill_stalled;
static bool yudi_refill_foreground;
enum yudi_denial_recovery_state {
	YUDI_DENIAL_INACTIVE,
	YUDI_DENIAL_PENDING,
	YUDI_DENIAL_CONSUMED,
};
static enum yudi_denial_recovery_state yudi_refill_denial_state;
static unsigned long yudi_refill_denial_until;
static unsigned long yudi_next_denial_recovery;
static bool yudi_denial_recovery_rate_limited;
static atomic_long_t yudi_denial_recovery_epochs;
static atomic_long_t yudi_denial_reclaim_attempts;
static atomic_long_t yudi_denial_reclaim_groups;
static atomic_long_t yudi_denial_refill_groups;
static atomic_long_t yudi_refill_runs;
static atomic_long_t yudi_admission_refill_runs;
static atomic_long_t yudi_proactive_ramp_batches;
static atomic_long_t yudi_proactive_extra_groups;
static atomic_long_t yudi_proactive_stop_miss;
static atomic_long_t yudi_proactive_stop_memory;
static atomic_long_t yudi_proactive_stop_shrinker;
static atomic_long_t yudi_fast_group_eagain;
static atomic_long_t yudi_fast_metadata_eagain;
static atomic_long_t yudi_fast_floor_eagain;
static atomic_long_t yudi_fast_floor_full_takes;
static atomic_long_t yudi_foreground_refill_rearms;
static atomic_long_t yudi_foreground_reclaim_attempts;
static atomic_long_t yudi_foreground_reclaim_successes;
static atomic_long_t yudi_refill_groups;
static atomic_long_t yudi_refill_misses;
static atomic_long_t yudi_refill_low_memory;
static DECLARE_WAIT_QUEUE_HEAD(yudi_group_wait_queue);
static atomic_t yudi_group_wait_owned;
static atomic_long_t yudi_group_wait_attempts;
static atomic_long_t yudi_group_wait_successes;
static atomic_long_t yudi_group_rechecks;
static atomic_long_t yudi_group_recheck_hits;

static bool yudi_recycle_suppressed(void)
{
	return yudi_recycle_suppress_until &&
	       time_before(jiffies, yudi_recycle_suppress_until);
}

/* The free list contains complete order-2 groups, not available byte estimates. */
static void yudi_observe_group_demand(unsigned int groups)
{
	bool notify = false;

	if (!yudi_recycle_cap || groups < IDLE_LOW_GROUPS)
		return;
	spin_lock(&yudi_recycle_lock);
	if (!yudi_idle_stock_low &&
	    yudi_recycle_count < min(groups, IDLE_HIGH_GROUPS)) {
		yudi_idle_stock_low = true;
		notify = true;
	}
	spin_unlock(&yudi_recycle_lock);
	if (notify)
		yudi_request_pressure();
}

/* A non-NULL withheld result opts into the fast endpoint's floor. */
static struct page *yudi_recycle_pop(bool *withheld)
{
	struct page *group = NULL;
	bool hold = false;

	spin_lock(&yudi_recycle_lock);
	if (withheld && yudi_fast_floor_active) {
		if (time_after_eq(jiffies, yudi_fast_floor_until))
			yudi_fast_floor_active = false;
		else
			hold = yudi_recycle_count &&
			       yudi_recycle_count <= min(yudi_recycle_cap, FAST_FLOOR_GROUPS);
	}
	if (withheld)
		*withheld = hold;
	if (yudi_recycle_count && !hold)
		group = yudi_recycled_groups[--yudi_recycle_count];
	spin_unlock(&yudi_recycle_lock);
	return group;
}

static void yudi_note_fast_group_miss(bool withheld)
{
	if (withheld) {
		atomic_long_inc(&yudi_fast_floor_eagain);
		return;
	}

	atomic_long_inc(&yudi_fast_group_eagain);
	spin_lock(&yudi_recycle_lock);
	if (yudi_recycle_cap && !yudi_recycle_suppressed()) {
		yudi_fast_floor_until = jiffies + msecs_to_jiffies(FAST_FLOOR_HOLD_MS);
		yudi_fast_floor_active = true;
	}
	spin_unlock(&yudi_recycle_lock);
}

/* Record a real shortage for a recent normal allocation. Overlapping
 * requests refresh the maximum deficit instead of accumulating credits.
 */
static void yudi_note_return_demand(unsigned int groups)
{
	spin_lock(&yudi_recycle_lock);
	if (groups > yudi_recycle_count) {
		unsigned int missing = groups - yudi_recycle_count;

		missing = min_t(unsigned int, missing, RETURN_DEMAND_GROUPS);
		if (!yudi_return_demand_groups ||
		    time_after_eq(jiffies, yudi_return_demand_until))
			yudi_return_demand_groups = missing;
		else
			yudi_return_demand_groups = max(yudi_return_demand_groups, missing);
		yudi_return_demand_until = jiffies + msecs_to_jiffies(RETURN_DEMAND_MS);
	}
	spin_unlock(&yudi_recycle_lock);
}

enum yudi_recycle_reason {
	YUDI_RECYCLE_REFILL,
	YUDI_RECYCLE_UNWIND,
	YUDI_RECYCLE_RELEASE,
};

/* The caller owns the group. This either caches it intact or frees it. */
static bool yudi_recycle_put(struct page *group, enum yudi_recycle_reason reason,
			     bool demand_memory_available)
{
	unsigned int cap = yudi_recycle_cap;

	if (cap) {
		bool suppressed, retain_for_demand;

		spin_lock(&yudi_recycle_lock);
		if (reason == YUDI_RECYCLE_REFILL)
			cap = yudi_refill_target;
		suppressed = yudi_recycle_suppressed();
		/* Completed owners can cover a bounded, recent shortage. The
		 * shrinker can take these groups from the same list at any time.
		 */
		retain_for_demand = suppressed &&
			reason == YUDI_RECYCLE_RELEASE && demand_memory_available &&
			yudi_return_demand_groups &&
			time_before(jiffies, yudi_return_demand_until) &&
			yudi_recycle_count < RETURN_DEMAND_GROUPS;
		if ((!suppressed || retain_for_demand) && yudi_recycle_count < cap) {
			if (retain_for_demand) {
				yudi_return_demand_groups--;
				atomic_long_inc(&yudi_owner_return_demand_groups);
			}
			yudi_recycled_groups[yudi_recycle_count++] = group;
			if (yudi_recycle_count >= IDLE_HIGH_GROUPS)
				yudi_idle_stock_low = false;
			group = NULL;
		} else if (reason == YUDI_RECYCLE_RELEASE) {
			/* Count only a completed DMA-BUF's owned backing returned to Linux. */
			if (suppressed)
				atomic_long_inc(&yudi_owner_return_suppressed_groups);
			else
				atomic_long_inc(&yudi_owner_return_full_groups);
		}
		spin_unlock(&yudi_recycle_lock);
	}
	if (!group) {
		wake_up(&yudi_group_wait_queue);
		return true;
	}
	__free_pages(group, GROUP_ORDER);
	return false;
}

static void yudi_refill_workfn(struct work_struct *work);
static DECLARE_DELAYED_WORK(yudi_refill_work, yudi_refill_workfn);

/* Called with the recycle lock held. */
static bool yudi_refill_reclaim_ready(void)
{
	return !yudi_next_refill_reclaim ||
	       time_after_eq(jiffies, yudi_next_refill_reclaim);
}

enum yudi_refill_reason {
	YUDI_REFILL_MISS,
	YUDI_REFILL_ADMISSION,
	YUDI_REFILL_WAITER,
	YUDI_REFILL_DENIAL,
};

static bool yudi_request_refill(unsigned int desired, enum yudi_refill_reason reason)
{
	const unsigned int target = min(desired, yudi_recycle_cap);
	const bool foreground = reason == YUDI_REFILL_WAITER;
	const bool denial = reason == YUDI_REFILL_DENIAL;
	bool active;

	if (!target)
		return false;
	spin_lock(&yudi_recycle_lock);
	if (yudi_recycle_count >= target || yudi_recycle_suppressed())
		goto out;
	if (denial) {
		/* One pending recovery per refill run, without reviving a canceled run. */
		if (yudi_refill_denial_state != YUDI_DENIAL_INACTIVE ||
		    (yudi_refill_active && !yudi_refill_target) ||
		    (yudi_denial_recovery_rate_limited &&
		     time_before(jiffies, yudi_next_denial_recovery)))
			goto out;
		yudi_refill_denial_state = YUDI_DENIAL_PENDING;
		yudi_refill_denial_until = jiffies + msecs_to_jiffies(DENIAL_RECOVERY_MS);
		yudi_next_denial_recovery = jiffies + msecs_to_jiffies(REFILL_RECLAIM_COOLDOWN_MS);
		yudi_denial_recovery_rate_limited = true;
		atomic_long_inc(&yudi_denial_recovery_epochs);
	}
	if (yudi_refill_active) {
		if (!yudi_refill_target)
			goto out;
		yudi_refill_target = max(yudi_refill_target, target);
		yudi_refill_foreground |= foreground;
		goto observe_admission;
	}
	if (!denial && yudi_next_refill && time_before(jiffies, yudi_next_refill)) {
		/*
		 * Let a waiting allocation replenish stock again after progress.
		 * After an unsuccessful refill, require a reclaim slot to retry early.
		 */
		if (!foreground || (yudi_refill_stalled && !yudi_refill_reclaim_ready()))
			goto out;
		atomic_long_inc(&yudi_foreground_refill_rearms);
	}
	yudi_refill_active = true;
	yudi_refill_foreground = foreground;
	yudi_refill_target = target;
	yudi_refill_batches_left = REFILL_BATCH_LIMIT;
	yudi_refill_empty_batches = 0;
	yudi_refill_batch_groups = REFILL_BATCH_GROUPS;
	yudi_refill_groups_left = REFILL_ACCEPT_LIMIT;
	atomic_long_inc(&yudi_refill_runs);
	if (reason == YUDI_REFILL_ADMISSION)
		atomic_long_inc(&yudi_admission_refill_runs);
	queue_delayed_work(system_unbound_wq, &yudi_refill_work,
			   reason == YUDI_REFILL_MISS ? msecs_to_jiffies(REFILL_START_MS) : 0);
observe_admission:
	if (reason == YUDI_REFILL_ADMISSION) {
		yudi_refill_admission_active = true;
		yudi_refill_admission_until = jiffies + msecs_to_jiffies(REFILL_ADMISSION_HISTORY_MS);
	}
out:
	active = yudi_refill_active && yudi_refill_target;
	spin_unlock(&yudi_recycle_lock);
	return active;
}

static void yudi_request_admission_refill(unsigned int groups)
{
	/* Start bounded background refill before one request can drain stock. */
	if (groups >= IDLE_HIGH_GROUPS)
		yudi_request_refill(groups + REFILL_ADMISSION_HEADROOM_GROUPS, YUDI_REFILL_ADMISSION);
}

/* Compaction can sleep. Confine it to one worker and keep the wait deadline
 * in the allocating task independent of how long direct reclaim takes. */
static struct page *yudi_refill_reclaim_group(bool *from_denial)
{
	struct page *group = NULL;
	bool allowed, denial, foreground;

	*from_denial = false;
	if (!mutex_trylock(&yudi_normal_retry_lock))
		return NULL;
	spin_lock(&yudi_recycle_lock);
	foreground = yudi_refill_foreground && atomic_read(&yudi_group_wait_owned);
	denial = !foreground && yudi_refill_denial_state == YUDI_DENIAL_PENDING &&
		 time_before(jiffies, yudi_refill_denial_until);
	allowed = (foreground || denial) && yudi_refill_target && !yudi_recycle_count &&
		  !yudi_recycle_suppressed() && yudi_refill_reclaim_ready();
	if (allowed) {
		yudi_next_refill_reclaim = jiffies + msecs_to_jiffies(REFILL_RECLAIM_COOLDOWN_MS);
		/* An active waiter can use the same attempt ahead of recovery. */
		if (yudi_refill_denial_state == YUDI_DENIAL_PENDING)
			yudi_refill_denial_state = YUDI_DENIAL_CONSUMED;
	}
	spin_unlock(&yudi_recycle_lock);
	if (allowed && si_mem_available() >= 2 * yudi_recycle_cap * GROUP_PAGES) {
		if (denial)
			atomic_long_inc(&yudi_denial_reclaim_attempts);
		else
			atomic_long_inc(&yudi_foreground_reclaim_attempts);
		group = alloc_pages(GFP_KERNEL | __GFP_COMP | __GFP_NOWARN | __GFP_RETRY_MAYFAIL,
				    GROUP_ORDER);
		if (group && !denial)
			atomic_long_inc(&yudi_foreground_reclaim_successes);
		*from_denial = denial;
	}
	mutex_unlock(&yudi_normal_retry_lock);
	return group;
}

/* Called with the recycle lock held. Foreground and denial runs retain their batch size. */
static bool yudi_refill_can_ramp(void)
{
	return yudi_refill_admission_active &&
	       time_before(jiffies, yudi_refill_admission_until) &&
	       !yudi_refill_foreground && yudi_refill_denial_state == YUDI_DENIAL_INACTIVE &&
	       !yudi_recycle_suppressed();
}

static bool yudi_refill_memory_low(void)
{
	if (si_mem_available() >= 2 * yudi_recycle_cap * GROUP_PAGES)
		return false;
	atomic_long_inc(&yudi_refill_low_memory);
	return true;
}

static void yudi_refill_workfn(struct work_struct *work)
{
	unsigned int added = 0;
	unsigned int denial_added = 0;
	unsigned int batch;
	bool denial_batch = false;
	bool low_memory;
	bool missed = false;

	spin_lock(&yudi_recycle_lock);
	batch = yudi_refill_can_ramp() ? yudi_refill_batch_groups : REFILL_BATCH_GROUPS;
	batch = min(batch, yudi_refill_groups_left);
	spin_unlock(&yudi_recycle_lock);

	low_memory = READ_ONCE(yudi_refill_target) && yudi_refill_memory_low();
	if (batch > REFILL_BATCH_GROUPS)
		atomic_long_inc(&yudi_proactive_ramp_batches);

	/* Extra tranches still use NOWAIT and observe fresh memory and demand. */
	while (!low_memory && added < batch &&
	       READ_ONCE(yudi_recycle_count) < READ_ONCE(yudi_refill_target)) {
		struct page *group;
		bool from_denial = false;

		if (added && added % REFILL_BATCH_GROUPS == 0) {
			bool still_ramping;

			spin_lock(&yudi_recycle_lock);
			still_ramping = !missed && yudi_refill_can_ramp();
			spin_unlock(&yudi_recycle_lock);
			if (!still_ramping)
				break;
			low_memory = yudi_refill_memory_low();
			if (low_memory)
				break;
		}

		group = alloc_pages(GFP_NOWAIT | __GFP_COMP | __GFP_NOWARN, GROUP_ORDER);
		if (!group) {
			missed = true;
			atomic_long_inc(&yudi_refill_misses);
			if (added < REFILL_BATCH_GROUPS &&
			    (READ_ONCE(yudi_refill_foreground) ||
			     READ_ONCE(yudi_refill_denial_state) == YUDI_DENIAL_PENDING))
				group = yudi_refill_reclaim_group(&from_denial);
			if (!group)
				break;
		}
		if (!yudi_recycle_put(group, YUDI_RECYCLE_REFILL, false))
			break;
		if (from_denial) {
			atomic_long_inc(&yudi_denial_reclaim_groups);
			denial_batch = true;
		}
		if (denial_batch)
			denial_added++;
		added++;
	}
	atomic_long_add(added, &yudi_refill_groups);
	atomic_long_add(denial_added, &yudi_denial_refill_groups);
	if (added > REFILL_BATCH_GROUPS)
		atomic_long_add(added - REFILL_BATCH_GROUPS, &yudi_proactive_extra_groups);
	if (batch > REFILL_BATCH_GROUPS) {
		if (missed)
			atomic_long_inc(&yudi_proactive_stop_miss);
		if (low_memory)
			atomic_long_inc(&yudi_proactive_stop_memory);
	}

	spin_lock(&yudi_recycle_lock);
	yudi_refill_groups_left -= added;
	if (batch && added == batch && !missed && yudi_refill_can_ramp())
		yudi_refill_batch_groups = min(batch * 2, REFILL_RAMP_MAX_GROUPS);
	else
		yudi_refill_batch_groups = REFILL_BATCH_GROUPS;
	if (yudi_refill_denial_state == YUDI_DENIAL_PENDING &&
	    time_after_eq(jiffies, yudi_refill_denial_until))
		yudi_refill_denial_state = YUDI_DENIAL_CONSUMED;
	yudi_refill_empty_batches = added ? 0 : yudi_refill_empty_batches + 1;
	if (low_memory || yudi_recycle_count >= yudi_refill_target ||
	    !yudi_refill_groups_left || --yudi_refill_batches_left == 0 ||
	    (yudi_refill_empty_batches >= REFILL_EMPTY_LIMIT &&
	     yudi_refill_denial_state != YUDI_DENIAL_PENDING)) {
		yudi_refill_stalled = low_memory ||
				     yudi_refill_empty_batches >= REFILL_EMPTY_LIMIT;
		yudi_refill_target = 0;
		yudi_refill_active = false;
		yudi_refill_foreground = false;
		yudi_refill_admission_active = false;
		yudi_refill_denial_state = YUDI_DENIAL_INACTIVE;
		yudi_next_refill = jiffies + msecs_to_jiffies(PRESSURE_INTERVAL_MS);
	} else {
		unsigned long delay = msecs_to_jiffies(REFILL_RETRY_MS);

		/* A waiter has one deadline across all remaining groups. Keep
		 * successful nonblocking batches near its buddy-recheck cadence.
		 */
		if (added && !missed && yudi_refill_foreground &&
		    atomic_read(&yudi_group_wait_owned))
			delay = msecs_to_jiffies(GROUP_RECHECK_MS);
		queue_delayed_work(system_unbound_wq, &yudi_refill_work, delay);
	}
	spin_unlock(&yudi_recycle_lock);
	wake_up(&yudi_group_wait_queue);
}

static void yudi_cancel_refill(void)
{
	spin_lock(&yudi_recycle_lock);
	yudi_refill_target = 0;
	yudi_refill_admission_active = false;
	yudi_refill_denial_state = YUDI_DENIAL_CONSUMED;
	spin_unlock(&yudi_recycle_lock);
	cancel_delayed_work_sync(&yudi_refill_work);
}

static unsigned long yudi_count_recycled(struct shrinker *shrinker,
					 struct shrink_control *sc)
{
	unsigned int count = READ_ONCE(yudi_recycle_count);

	return count ? (unsigned long)count * GROUP_PAGES : SHRINK_EMPTY;
}

static unsigned long yudi_scan_recycled(struct shrinker *shrinker,
					struct shrink_control *sc)
{
	unsigned long freed = 0;

	/* Leave returned groups to the host while the shrinker reclaims. */
	spin_lock(&yudi_recycle_lock);
	if (sc->nr_to_scan) {
		yudi_fast_floor_active = false;
		if (yudi_refill_batch_groups > REFILL_BATCH_GROUPS && yudi_refill_can_ramp())
			atomic_long_inc(&yudi_proactive_stop_shrinker);
		yudi_refill_admission_active = false;
		yudi_refill_batch_groups = REFILL_BATCH_GROUPS;
		if (yudi_refill_denial_state == YUDI_DENIAL_PENDING)
			yudi_refill_denial_state = YUDI_DENIAL_CONSUMED;
	}
	if (sc->nr_to_scan && yudi_recycle_count) {
		yudi_recycle_suppress_until = jiffies + msecs_to_jiffies(PRESSURE_INTERVAL_MS);
		yudi_refill_target = 0;
	}
	spin_unlock(&yudi_recycle_lock);
	while (freed < sc->nr_to_scan) {
		struct page *group = yudi_recycle_pop(NULL);

		if (!group)
			break;
		__free_pages(group, GROUP_ORDER);
		freed += GROUP_PAGES;
	}
	if (freed) {
		atomic_long_add(freed / GROUP_PAGES, &yudi_recycle_reclaimed);
		yudi_request_pressure();
	}
	return freed;
}

static struct shrinker yudi_recycle_shrinker = {
	.count_objects = yudi_count_recycled,
	.scan_objects = yudi_scan_recycled,
	.seeks = DEFAULT_SEEKS,
};

struct yudi_pool {
	unsigned long charged_bytes;
	atomic_long_t rejected_budget;
	atomic_long_t rejected_page_group;
};

static struct yudi_pool normal_pool;
static struct yudi_pool scanout_pool;
static struct yudi_pool video_pool;
static DEFINE_SPINLOCK(yudi_charge_lock);
static unsigned long yudi_charged_bytes;

/* Existing video stats use this size tag. It does not affect admission. */
static bool yudi_video_size_tag(size_t size)
{
	return size == VIDEO_TAG_BYTES || size == VIDEO_TAG_BYTES_EXACT;
}

static int yudi_pool_stats_get(char *out, const struct kernel_param *parameter)
{
	const struct yudi_pool *pool = parameter->arg;
	unsigned long charged;
	unsigned long total;

	spin_lock(&yudi_charge_lock);
	charged = pool->charged_bytes;
	total = yudi_charged_bytes;
	spin_unlock(&yudi_charge_lock);

	return scnprintf(out, PAGE_SIZE,
			 "charged_bytes=%lu budget_bytes=%lu rejected_budget=%ld rejected_page_group=%ld "
			 "recycled_bytes=%lu reuse_groups=%ld reclaimed_groups=%ld "
			 "group_retry_attempts=%ld group_retry_successes=%ld "
			 "reserve_bytes=0 reserve_free_bytes=0 reserve_borrows=0 "
			 "reserve_misses=0 reserve_groups_borrowed=0 "
			 "reclaim_bursts=%ld reclaim_burst_groups=%ld "
			 "shared_charged_bytes=%lu scanout_floor_bytes=%lu "
			 "refill_runs=%ld refill_groups=%ld refill_misses=%ld refill_low_memory=%ld "
			 "group_wait_attempts=%ld group_wait_successes=%ld foreground_refill_rearms=%ld "
			 "foreground_reclaim_attempts=%ld foreground_reclaim_successes=%ld "
			 "group_rechecks=%ld group_recheck_hits=%ld admission_refill_runs=%ld "
			 "fast_group_eagain=%ld fast_metadata_eagain=%ld fast_floor_eagain=%ld "
			 "denial_recovery_epochs=%ld denial_reclaim_attempts=%ld "
			 "denial_reclaim_groups=%ld denial_refill_groups=%ld "
			 "proactive_ramp_batches=%ld proactive_extra_groups=%ld "
			 "proactive_stop_miss=%ld proactive_stop_memory=%ld proactive_stop_shrinker=%ld "
			 "owner_return_full_groups=%ld owner_return_suppressed_groups=%ld "
			 "fast_floor_full_takes=%ld owner_return_demand_groups=%ld\n",
			 charged,
			 (unsigned long)budget_mib << 20,
			 atomic_long_read(&pool->rejected_budget),
			 atomic_long_read(&pool->rejected_page_group),
			 pool == &normal_pool ? (unsigned long)READ_ONCE(yudi_recycle_count) * GROUP_BYTES : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_recycle_hits) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_recycle_reclaimed) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_normal_retry_attempts) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_normal_retry_successes) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_reclaim_burst_sessions) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_reclaim_burst_groups) : 0,
			 total, (unsigned long)scanout_budget_mib << 20,
			 pool == &normal_pool ? atomic_long_read(&yudi_refill_runs) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_refill_groups) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_refill_misses) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_refill_low_memory) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_group_wait_attempts) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_group_wait_successes) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_foreground_refill_rearms) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_foreground_reclaim_attempts) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_foreground_reclaim_successes) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_group_rechecks) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_group_recheck_hits) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_admission_refill_runs) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_fast_group_eagain) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_fast_metadata_eagain) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_fast_floor_eagain) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_denial_recovery_epochs) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_denial_reclaim_attempts) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_denial_reclaim_groups) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_denial_refill_groups) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_proactive_ramp_batches) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_proactive_extra_groups) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_proactive_stop_miss) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_proactive_stop_memory) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_proactive_stop_shrinker) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_owner_return_full_groups) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_owner_return_suppressed_groups) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_fast_floor_full_takes) : 0,
			 pool == &normal_pool ? atomic_long_read(&yudi_owner_return_demand_groups) : 0);
}

static const struct kernel_param_ops yudi_pool_stats_ops = {
	.get = yudi_pool_stats_get,
};
module_param_cb(pool_stats, &yudi_pool_stats_ops, &normal_pool, 0444);
module_param_cb(scanout_pool_stats, &yudi_pool_stats_ops, &scanout_pool, 0444);
module_param_cb(video_pool_stats, &yudi_pool_stats_ops, &video_pool, 0444);
MODULE_PARM_DESC(pool_stats, "Normal usage and counters for the shared idle cache");
MODULE_PARM_DESC(scanout_pool_stats, "Display usage and failure counters");
MODULE_PARM_DESC(video_pool_stats, "Video-size-tagged usage and failure counters");

static bool yudi_charge(struct yudi_pool *pool, size_t size)
{
	const unsigned long cap = (unsigned long)budget_mib << 20;
	const unsigned long display_floor = (unsigned long)scanout_budget_mib << 20;
	unsigned long available;
	bool admitted;

	/* Display can consume its floor or other space unused in the shared budget. */
	spin_lock(&yudi_charge_lock);
	available = cap - yudi_charged_bytes;
	if (pool != &scanout_pool)
		available = min(available, cap - display_floor -
				(yudi_charged_bytes - scanout_pool.charged_bytes));
	admitted = size <= available;
	if (admitted) {
		yudi_charged_bytes += size;
		pool->charged_bytes += size;
	}
	spin_unlock(&yudi_charge_lock);
	if (!admitted)
		atomic_long_inc(&pool->rejected_budget);
	/* A second request of this size would exhaust the eligible headroom. */
	if (!admitted || available - size < size)
		yudi_request_pressure();
	return admitted;
}

static void yudi_uncharge(struct yudi_pool *pool, size_t size)
{
	spin_lock(&yudi_charge_lock);
	pool->charged_bytes -= size;
	yudi_charged_bytes -= size;
	spin_unlock(&yudi_charge_lock);
}

struct yudi_buffer {
	struct mutex lock;
	struct list_head attachments;
	/* The first page of each 16 KiB run. Borrowed runs need not be compound pages. */
	struct page **group_heads;
	size_t size;
	u16 groups;
	bool published;
	unsigned int vmap_refs;
	void *vaddr;
	struct module *borrower;
	struct yudi_pool *pool;
};

static_assert(MAX_BUFFER / GROUP_BYTES <= U16_MAX);

struct yudi_attachment {
	struct list_head next;
	struct sg_table sg;
	struct device *dev;
	bool mapped;
};

static struct page *yudi_buffer_page(const struct yudi_buffer *buffer,
				     unsigned long index)
{
	return nth_page(buffer->group_heads[index / GROUP_PAGES], index % GROUP_PAGES);
}

static bool yudi_adjacent_groups(const struct yudi_buffer *buffer, unsigned int index)
{
	return page_to_pfn(buffer->group_heads[index]) ==
	       page_to_pfn(buffer->group_heads[index - 1]) + GROUP_PAGES;
}

static int yudi_build_sg_table(const struct yudi_buffer *buffer, struct sg_table *table)
{
	struct scatterlist *sg;
	unsigned int entries = 1;
	unsigned int first = 0;
	int ret;

	if (!buffer->groups)
		return -EINVAL;

	/* Match the existing PFN-contiguous runs. MAX_BUFFER fits one SG segment. */
	for (unsigned int i = 1; i < buffer->groups; i++)
		if (!yudi_adjacent_groups(buffer, i))
			entries++;

	ret = sg_alloc_table(table, entries, GFP_KERNEL);
	if (ret)
		return ret;

	sg = table->sgl;
	for (unsigned int i = 1; i < buffer->groups; i++) {
		if (yudi_adjacent_groups(buffer, i))
			continue;

		sg_set_page(sg, buffer->group_heads[first], (i - first) * GROUP_BYTES, 0);
		sg = sg_next(sg);
		first = i;
	}
	sg_set_page(sg, buffer->group_heads[first], (buffer->groups - first) * GROUP_BYTES, 0);
	return 0;
}

static int yudi_attach(struct dma_buf *dma, struct dma_buf_attachment *attachment)
{
	struct yudi_buffer *buffer = dma->priv;
	struct yudi_attachment *a;
	int ret;

	a = kzalloc(sizeof(*a), GFP_KERNEL);
	if (!a)
		return -ENOMEM;
	ret = yudi_build_sg_table(buffer, &a->sg);
	if (ret) {
		kfree(a);
		return ret;
	}
	a->dev = attachment->dev;
	attachment->priv = a;
	mutex_lock(&buffer->lock);
	list_add(&a->next, &buffer->attachments);
	mutex_unlock(&buffer->lock);
	return 0;
}

static void yudi_detach(struct dma_buf *dma, struct dma_buf_attachment *attachment)
{
	struct yudi_buffer *buffer = dma->priv;
	struct yudi_attachment *a = attachment->priv;

	mutex_lock(&buffer->lock);
	list_del(&a->next);
	mutex_unlock(&buffer->lock);
	sg_free_table(&a->sg);
	kfree(a);
}

static struct sg_table *yudi_map(struct dma_buf_attachment *attachment,
				enum dma_data_direction direction)
{
	struct yudi_buffer *buffer = attachment->dmabuf->priv;
	struct yudi_attachment *a = attachment->priv;
	int rc;

	mutex_lock(&buffer->lock);
	rc = dma_map_sgtable(a->dev, &a->sg, direction, attachment->dma_map_attrs);
	if (!rc)
		a->mapped = true;
	mutex_unlock(&buffer->lock);
	return rc ? ERR_PTR(rc) : &a->sg;
}

static void yudi_unmap(struct dma_buf_attachment *attachment, struct sg_table *sg,
		       enum dma_data_direction direction)
{
	struct yudi_buffer *buffer = attachment->dmabuf->priv;
	struct yudi_attachment *a = attachment->priv;

	mutex_lock(&buffer->lock);
	dma_unmap_sgtable(a->dev, sg, direction, attachment->dma_map_attrs);
	a->mapped = false;
	mutex_unlock(&buffer->lock);
}

static int yudi_begin(struct dma_buf *dma, enum dma_data_direction direction)
{
	struct yudi_buffer *buffer = dma->priv;
	struct yudi_attachment *a;

	mutex_lock(&buffer->lock);
	if (buffer->vaddr)
		invalidate_kernel_vmap_range(buffer->vaddr, buffer->size);
	list_for_each_entry(a, &buffer->attachments, next)
		if (a->mapped)
			dma_sync_sgtable_for_cpu(a->dev, &a->sg, direction);
	mutex_unlock(&buffer->lock);
	return 0;
}

static int yudi_end(struct dma_buf *dma, enum dma_data_direction direction)
{
	struct yudi_buffer *buffer = dma->priv;
	struct yudi_attachment *a;

	mutex_lock(&buffer->lock);
	if (buffer->vaddr)
		flush_kernel_vmap_range(buffer->vaddr, buffer->size);
	list_for_each_entry(a, &buffer->attachments, next)
		if (a->mapped)
			dma_sync_sgtable_for_device(a->dev, &a->sg, direction);
	mutex_unlock(&buffer->lock);
	return 0;
}

static int yudi_mmap(struct dma_buf *dma, struct vm_area_struct *vma)
{
	struct yudi_buffer *buffer = dma->priv;
	unsigned long offset = vma->vm_pgoff;
	unsigned long count = (vma->vm_end - vma->vm_start) >> PAGE_SHIFT;
	unsigned long total = buffer->size >> PAGE_SHIFT;

	if (!(vma->vm_flags & VM_SHARED) || offset > total || count > total - offset)
		return -EINVAL;
	for (unsigned long i = 0; i < count; i++) {
		int rc = remap_pfn_range(vma, vma->vm_start + (i << PAGE_SHIFT),
					 page_to_pfn(yudi_buffer_page(buffer, offset + i)),
					 PAGE_SIZE, vma->vm_page_prot);
		if (rc)
			return rc;
	}
	return 0;
}

static void *yudi_vmap(struct dma_buf *dma)
{
	struct yudi_buffer *buffer = dma->priv;
	void *address;

	mutex_lock(&buffer->lock);
	if (!buffer->vaddr) {
		unsigned int count = buffer->size / PAGE_SIZE;
		struct page **pages = kvmalloc_array(count, sizeof(*pages), GFP_KERNEL);

		if (pages) {
			for (unsigned int i = 0; i < count; i++)
				pages[i] = yudi_buffer_page(buffer, i);
			buffer->vaddr = vmap(pages, count, VM_MAP, PAGE_KERNEL);
			kvfree(pages);
		}
	}
	address = buffer->vaddr;
	if (address)
		buffer->vmap_refs++;
	mutex_unlock(&buffer->lock);
	return address ?: ERR_PTR(-ENOMEM);
}

static void yudi_vunmap(struct dma_buf *dma, void *vaddr)
{
	struct yudi_buffer *buffer = dma->priv;

	mutex_lock(&buffer->lock);
	if (!--buffer->vmap_refs) {
		vunmap(buffer->vaddr);
		buffer->vaddr = NULL;
	}
	mutex_unlock(&buffer->lock);
}

static void yudi_append_group(struct yudi_buffer *buffer, struct page *group)
{
	buffer->group_heads[buffer->groups++] = group;
}

/*
 * Only reached after the fast floor withheld a group and the buddy allocation
 * missed. Touch the floor only if this can finish the allocation in one take.
 * The slow waiter claims ownership under the same lock; the shrinker and
 * ordinary cache operations also serialize against this checkout.
 */
static bool yudi_recycle_finish_fast(struct yudi_buffer *buffer,
				    unsigned int remaining)
{
	bool finished = false;

	spin_lock(&yudi_recycle_lock);
	if (yudi_fast_floor_active && time_before(jiffies, yudi_fast_floor_until) &&
	    !yudi_recycle_suppressed() && !atomic_read(&yudi_group_wait_owned) &&
	    yudi_recycle_count >= remaining) {
		for (unsigned int i = 0; i < remaining; i++)
			yudi_append_group(buffer, yudi_recycled_groups[--yudi_recycle_count]);
		finished = true;
	}
	spin_unlock(&yudi_recycle_lock);
	if (finished) {
		atomic_long_add(remaining, &yudi_recycle_hits);
		atomic_long_inc(&yudi_fast_floor_full_takes);
	}
	return finished;
}

static void yudi_free(struct yudi_buffer *buffer, enum yudi_recycle_reason reason)
{
	/* Borrowed scanout pages stay with their owner. */
	if (buffer->borrower) {
		module_put(buffer->borrower);
	} else {
		/* Sample the existing refill memory floor once for this release. */
		bool demand_memory_available = reason == YUDI_RECYCLE_RELEASE &&
			yudi_recycle_cap && READ_ONCE(yudi_return_demand_groups) &&
			si_mem_available() >= 2 * yudi_recycle_cap * GROUP_PAGES;

		for (unsigned int i = 0; i < buffer->groups; i++)
			yudi_recycle_put(buffer->group_heads[i], reason, demand_memory_available);
	}
	kvfree(buffer->group_heads);
	yudi_uncharge(buffer->pool, buffer->size);
	kfree(buffer);
}

static void yudi_release(struct dma_buf *dma)
{
	struct yudi_buffer *buffer = dma->priv;

	yudi_free(buffer, buffer->published ? YUDI_RECYCLE_RELEASE : YUDI_RECYCLE_UNWIND);
}

static const struct dma_buf_ops yudi_ops = {
	.attach = yudi_attach, .detach = yudi_detach,
	.map_dma_buf = yudi_map, .unmap_dma_buf = yudi_unmap,
	.begin_cpu_access = yudi_begin, .end_cpu_access = yudi_end,
	.mmap = yudi_mmap, .vmap = yudi_vmap, .vunmap = yudi_vunmap,
	.release = yudi_release,
};

static struct dma_buf *yudi_export_buffer(struct yudi_buffer *buffer)
{
	DEFINE_DMA_BUF_EXPORT_INFO(info);
	struct dma_buf *dma;

	info.exp_name = "yudi-dma16";
	info.owner = THIS_MODULE;
	info.ops = &yudi_ops;
	info.size = buffer->size;
	info.flags = O_RDWR;
	info.priv = buffer;
	dma = dma_buf_export(&info);
	if (IS_ERR(dma))
		yudi_free(buffer, YUDI_RECYCLE_UNWIND);
	return dma;
}

struct yudi_reclaim_window {
	unsigned long deadline;
	unsigned int remaining;
	bool considered;
	bool held;
};

static void yudi_end_reclaim_window(struct yudi_reclaim_window *window)
{
	if (!window->held)
		return;

	yudi_next_normal_retry = jiffies + msecs_to_jiffies(RECLAIM_COOLDOWN_MS);
	window->held = false;
	mutex_unlock(&yudi_normal_retry_lock);
}

/* At most one active window across normal allocations. Check the deadline
 * before each reclaim call; the page allocator can sleep during a call. */
static struct page *yudi_retry_normal_group(struct yudi_reclaim_window *window,
					   gfp_t flags, bool burst)
{
	struct page *group;

	if (!window->considered) {
		window->considered = true;
		if (!mutex_trylock(&yudi_normal_retry_lock))
			return NULL;
		if (yudi_next_normal_retry && time_before(jiffies, yudi_next_normal_retry)) {
			mutex_unlock(&yudi_normal_retry_lock);
			return NULL;
		}
		window->held = true;
		window->deadline = jiffies + msecs_to_jiffies(RECLAIM_BURST_MS);
		window->remaining = burst ? RECLAIM_BURST_GROUPS : 1;
		if (burst)
			atomic_long_inc(&yudi_reclaim_burst_sessions);
	}
	if (!window->held)
		return NULL;
	if (time_after_eq(jiffies, window->deadline)) {
		yudi_end_reclaim_window(window);
		return NULL;
	}

	window->remaining--;
	atomic_long_inc(&yudi_normal_retry_attempts);
	group = alloc_pages((flags & ~__GFP_NORETRY) | __GFP_RETRY_MAYFAIL,
			    GROUP_ORDER);
	if (group) {
		atomic_long_inc(&yudi_normal_retry_successes);
		if (burst)
			atomic_long_inc(&yudi_reclaim_burst_groups);
	}
	if (!group || !window->remaining)
		yudi_end_reclaim_window(window);
	return group;
}

static bool yudi_try_claim_group_wait(void)
{
	bool owned;

	spin_lock(&yudi_recycle_lock);
	owned = atomic_cmpxchg(&yudi_group_wait_owned, 0, 1) == 0;
	spin_unlock(&yudi_recycle_lock);
	return owned;
}

static struct page *yudi_wait_normal_group(unsigned long deadline, unsigned int missing)
{
	struct page *group;

	for (;;) {
		unsigned long now = jiffies;
		unsigned long interval;
		long waited;

		if (time_after_eq(now, deadline))
			return NULL;
		group = yudi_recycle_pop(NULL);
		if (group) {
			atomic_long_inc(&yudi_recycle_hits);
			return group;
		}
		/* A completed batch can be consumed before this waiter resumes.
		 * Let the refill's shared state and guards decide whether to rearm.
		 */
		if (!READ_ONCE(yudi_refill_active) || !READ_ONCE(yudi_refill_foreground))
			yudi_request_refill(missing, YUDI_REFILL_WAITER);
		now = jiffies;
		if (time_after_eq(now, deadline))
			return NULL;
		interval = min(deadline - now, msecs_to_jiffies(GROUP_RECHECK_MS));
		waited = wait_event_killable_timeout(yudi_group_wait_queue,
						    READ_ONCE(yudi_recycle_count), interval);
		if (waited < 0)
			return NULL;
		if (waited == 0 && time_before(jiffies, deadline)) {
			/* Page returns to the buddy allocator need not wake this cache. */
			atomic_long_inc(&yudi_group_rechecks);
			group = alloc_pages(GFP_NOWAIT | __GFP_COMP | __GFP_NOWARN, GROUP_ORDER);
			if (group) {
				atomic_long_inc(&yudi_group_recheck_hits);
				return group;
			}
		}
	}
}

static struct dma_buf *yudi_allocate(struct yudi_pool *pool, size_t size, bool fast)
{
	const unsigned int groups = size / GROUP_BYTES;
	/* Small fast BOs use the buddy directly and leave recycled stock for
	 * larger allocations. A caller can use its CMA fallback immediately. */
	const bool small_fast = fast && size < SZ_64K;
	const bool recycle = !small_fast && yudi_recycle_cap != 0;
	const bool reclaim = !fast && pool != &scanout_pool && READ_ONCE(normal_group_retry);
	const bool burst = reclaim && size >= SZ_4M && READ_ONCE(normal_reclaim_burst);
	const bool wait_allowed = recycle && reclaim && pool == &normal_pool &&
				  size >= SZ_1M && size <= SZ_8M &&
				  READ_ONCE(normal_group_wait);
	const bool watch_return_demand = recycle && pool == &normal_pool &&
					 size >= SZ_1M && size <= SZ_8M;
	const gfp_t metadata_flags = fast ? GFP_NOWAIT | __GFP_NOWARN : GFP_KERNEL;
	const gfp_t allocation_flags = fast ? GFP_NOWAIT : GFP_KERNEL | __GFP_NORETRY;
	const gfp_t flags = allocation_flags | __GFP_COMP | __GFP_NOWARN |
			    (recycle ? 0 : __GFP_ZERO);
	struct yudi_reclaim_window window = {};
	struct yudi_buffer *buffer;
	bool refill_requested = false;
	bool wait_owned = false;
	unsigned long wait_deadline = 0;

	if (!yudi_charge(pool, size))
		return ERR_PTR(-ENOMEM);
	if (!fast && pool != &scanout_pool)
		yudi_request_admission_refill(groups);
	buffer = kzalloc(sizeof(*buffer), metadata_flags);
	if (!buffer) {
		yudi_uncharge(pool, size);
		goto metadata_failed;
	}
	buffer->pool = pool;
	buffer->size = size;
	mutex_init(&buffer->lock);
	INIT_LIST_HEAD(&buffer->attachments);
	buffer->group_heads = kvmalloc_array(groups, sizeof(*buffer->group_heads),
					     metadata_flags);
	if (!buffer->group_heads) {
		yudi_free(buffer, YUDI_RECYCLE_UNWIND);
		goto metadata_failed;
	}
	if (fast && !small_fast)
		yudi_request_admission_refill(groups);
	yudi_observe_group_demand(groups);
	if (watch_return_demand)
		yudi_note_return_demand(groups);
	/* GFP_KERNEL without __GFP_MOVABLE keeps these out of CMA. */
	for (unsigned int i = 0; i < groups; i++) {
		bool withheld = false;
		bool *floor_result = fast ? &withheld : NULL;
		struct page *group = recycle ? yudi_recycle_pop(floor_result) : NULL;

		if (group)
			atomic_long_inc(&yudi_recycle_hits);
		else
			group = alloc_pages(wait_owned ?
					    GFP_NOWAIT | __GFP_COMP | __GFP_NOWARN : flags,
					    GROUP_ORDER);
		if (!group && recycle) {
			/* The first allocator call can race a return to the cache. */
			group = yudi_recycle_pop(floor_result);
			if (group)
				atomic_long_inc(&yudi_recycle_hits);
		}
		if (!group && small_fast)
			goto no_pages;
		if (!group && fast && withheld && yudi_recycle_finish_fast(buffer, groups - i))
			break;
		if (!group && watch_return_demand)
			yudi_note_return_demand(groups - i);
		if (!group && fast) {
			/* Protect the returned prefix before the next fast attempt. */
			yudi_note_fast_group_miss(withheld);
			yudi_free(buffer, YUDI_RECYCLE_UNWIND);
			yudi_request_pressure();
			/* The next request starts empty after returning the prefix. */
			yudi_request_refill(groups, YUDI_REFILL_MISS);
			return ERR_PTR(-EAGAIN);
		}
		if (!group) {
			yudi_request_pressure();
			if (!refill_requested && pool != &scanout_pool) {
				yudi_request_refill(groups - i, YUDI_REFILL_MISS);
				refill_requested = true;
			}
		}
		if (!group && reclaim && !wait_owned)
			group = yudi_retry_normal_group(&window, flags, burst);
		if (!group && recycle && reclaim) {
			/* Retirements or refill may have added groups during slow reclaim. */
			group = yudi_recycle_pop(NULL);
			if (group)
				atomic_long_inc(&yudi_recycle_hits);
		}
		if (!group && wait_allowed) {
			if (!wait_owned && yudi_try_claim_group_wait()) {
				/* Keep the charged prefix and resume this allocation. */
				yudi_end_reclaim_window(&window);
				wait_owned = true;
				wait_deadline = jiffies + msecs_to_jiffies(GROUP_WAIT_MS);
				atomic_long_inc(&yudi_group_wait_attempts);
			}
			if (wait_owned) {
				group = yudi_wait_normal_group(wait_deadline, groups - i);
			}
		}
		if (!group) {
			atomic_long_inc(&pool->rejected_page_group);
			pr_info_ratelimited("yudi-dma16: page-group denied pool=%s bytes=%zu at=%u\n",
					    pool == &normal_pool ? "normal" :
					    pool == &video_pool ? "video" : "scanout",
					    size, buffer->groups);
			goto no_pages;
		}
		yudi_append_group(buffer, group);
	}
	yudi_end_reclaim_window(&window);
	if (wait_owned) {
		atomic_long_inc(&yudi_group_wait_successes);
		atomic_set(&yudi_group_wait_owned, 0);
	}
	/*
	 * A failed allocation never becomes visible to a borrower. Clearing only
	 * complete buffers avoids re-clearing the same pages on every retry.
	 */
	if (recycle)
		for (unsigned int i = 0; i < size / PAGE_SIZE; i++)
			clear_highpage(yudi_buffer_page(buffer, i));
	return yudi_export_buffer(buffer);
no_pages:
	yudi_end_reclaim_window(&window);
	yudi_free(buffer, YUDI_RECYCLE_UNWIND);
	if (wait_owned)
		atomic_set(&yudi_group_wait_owned, 0);
	if (wait_allowed && !fatal_signal_pending(current))
		yudi_request_refill(groups, YUDI_REFILL_DENIAL);
	return ERR_PTR(small_fast ? -EAGAIN : -ENOMEM);
metadata_failed:
	if (!fast)
		return ERR_PTR(-ENOMEM);
	atomic_long_inc(&yudi_fast_metadata_eagain);
	return ERR_PTR(-EAGAIN);
}

/*
 * The XNU caller supplies its DRAM allocation bounds and has already pinned the
 * guest mappings. Keep the whole DRAM allocation alive while any DMA attachment
 * can reach it. The borrowed pages are accounted to this display pool.
 */
int yudi_import_guest_groups(struct module *owner, u64 base, u64 length, const u64 *groups,
			    unsigned int count);
int yudi_import_guest_groups(struct module *owner, u64 base, u64 length, const u64 *groups,
			    unsigned int count)
{
	struct yudi_buffer *buffer;
	struct dma_buf *dma;
	size_t size;
	int fd;

	if (!groups || !count || count > MAX_BUFFER / GROUP_BYTES ||
	    length < GROUP_BYTES || (base & (GROUP_BYTES - 1)) ||
	    length > U64_MAX - base)
		return -EINVAL;
	size = (size_t)count * GROUP_BYTES;
	for (unsigned int i = 0; i < count; i++) {
		if ((groups[i] & (GROUP_BYTES - 1)) || groups[i] < base ||
		    groups[i] - base > length - GROUP_BYTES)
			return -EINVAL;
		for (unsigned int j = 0; j < i; j++)
			if (groups[i] == groups[j])
				return -EINVAL;
		for (unsigned int j = 0; j < GROUP_PAGES; j++)
			if (!pfn_valid(PHYS_PFN(groups[i]) + j))
				return -EINVAL;
	}

	fd = get_unused_fd_flags(O_CLOEXEC);
	if (fd < 0)
		return fd;
	if (!yudi_charge(&scanout_pool, size)) {
		put_unused_fd(fd);
		return -ENOMEM;
	}
	buffer = kzalloc(sizeof(*buffer), GFP_KERNEL);
	if (!buffer)
		goto uncharge;
	if (!try_module_get(owner)) {
		kfree(buffer);
		goto uncharge;
	}

	buffer->borrower = owner;
	buffer->pool = &scanout_pool;
	buffer->size = size;
	mutex_init(&buffer->lock);
	INIT_LIST_HEAD(&buffer->attachments);
	buffer->group_heads = kvmalloc_array(count, sizeof(*buffer->group_heads), GFP_KERNEL);
	if (!buffer->group_heads) {
		yudi_free(buffer, YUDI_RECYCLE_UNWIND);
		put_unused_fd(fd);
		return -ENOMEM;
	}
	for (unsigned int i = 0; i < count; i++)
		yudi_append_group(buffer, pfn_to_page(PHYS_PFN(groups[i])));

	dma = yudi_export_buffer(buffer);
	if (IS_ERR(dma)) {
		put_unused_fd(fd);
		return PTR_ERR(dma);
	}
	fd_install(fd, dma->file);
	return fd;

uncharge:
	yudi_uncharge(&scanout_pool, size);
	put_unused_fd(fd);
	return -ENOMEM;
}
EXPORT_SYMBOL(yudi_import_guest_groups);

static long yudi_allocate_ioctl(unsigned int cmd, unsigned long arg, bool fast)
{
	struct dma_heap_allocation_data request;
	struct yudi_pool *pool;
	void __user *user = (void __user *)arg;
	struct dma_buf *dma;
	size_t size;
	int fd;

	if (IS_ENABLED(YUDI_SCANOUT_ONLY) && (fast || cmd != YUDI_DMA16_IOCTL_SCANOUT_ALLOC))
		return -ENOTTY;
	if (cmd != DMA_HEAP_IOCTL_ALLOC && (fast || cmd != YUDI_DMA16_IOCTL_SCANOUT_ALLOC))
		return -ENOTTY;
	if (copy_from_user(&request, user, sizeof(request)))
		return -EFAULT;
	if (!request.len || request.len > MAX_BUFFER || request.fd || request.heap_flags ||
	    (request.fd_flags & ~(O_CLOEXEC | O_ACCMODE)) ||
	    (request.fd_flags & O_ACCMODE) != O_RDWR)
		return -EINVAL;
	size = ALIGN(request.len, GROUP_BYTES);
	if (fast && ((size >= SZ_64K && size < SZ_1M) || size > SZ_8M))
		return -EINVAL;

	if (fast)
		pool = &normal_pool;
	else if (cmd == YUDI_DMA16_IOCTL_SCANOUT_ALLOC)
		pool = &scanout_pool;
	else if (yudi_video_size_tag(size))
		pool = &video_pool;
	else
		pool = &normal_pool;

	fd = get_unused_fd_flags(request.fd_flags);
	if (fd < 0)
		return fd;
	dma = yudi_allocate(pool, size, fast);
	if (IS_ERR(dma)) {
		put_unused_fd(fd);
		return PTR_ERR(dma);
	}
	request.fd = fd;
	if (copy_to_user(user, &request, sizeof(request))) {
		dma_buf_put(dma);
		put_unused_fd(fd);
		return -EFAULT;
	}
	/* Only a published allocation contributes completed-owner returns. */
	((struct yudi_buffer *)dma->priv)->published = true;
	fd_install(fd, dma->file);
	return 0;
}

static long yudi_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	return yudi_allocate_ioctl(cmd, arg, false);
}

static long yudi_fast_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	return yudi_allocate_ioctl(cmd, arg, true);
}

static const struct file_operations yudi_fops = {
	.owner = THIS_MODULE,
	.unlocked_ioctl = yudi_ioctl,
#ifdef CONFIG_COMPAT
	.compat_ioctl = compat_ptr_ioctl,
#endif
};

static struct miscdevice yudi_device = {
	.minor = MISC_DYNAMIC_MINOR,
	.name = "yudi-dma16",
	.fops = &yudi_fops,
	.mode = 0600,
};

static const struct file_operations yudi_fast_fops = {
	.owner = THIS_MODULE,
	.unlocked_ioctl = yudi_fast_ioctl,
#ifdef CONFIG_COMPAT
	.compat_ioctl = compat_ptr_ioctl,
#endif
};

static struct miscdevice yudi_fast_device = {
	.minor = MISC_DYNAMIC_MINOR,
	.name = "yudi,normal-fast",
	.fops = &yudi_fast_fops,
	.mode = 0600,
};

static bool yudi_fast_registered;

static int __init yudi_init(void)
{
	int rc;

	if (PAGE_SIZE * GROUP_PAGES != GROUP_BYTES || !budget_mib ||
	    scanout_budget_mib > MAX_SCANOUT_FLOOR_MIB || scanout_budget_mib > budget_mib ||
	    recycle_mib > MAX_IDLE_CACHE_MIB || recycle_mib > budget_mib)
		return -EINVAL;
	if (IS_ENABLED(YUDI_SCANOUT_ONLY))
		return misc_register(&yudi_device);
	if (recycle_mib) {
		yudi_recycle_cap = (recycle_mib * SZ_1M) / GROUP_BYTES;
		yudi_recycled_groups = kcalloc(yudi_recycle_cap,
				      sizeof(*yudi_recycled_groups), GFP_KERNEL);
		if (!yudi_recycled_groups)
			return -ENOMEM;
		rc = register_shrinker(&yudi_recycle_shrinker);
		if (rc)
			goto free_cache;
	}
	rc = misc_register(&yudi_device);
	if (!rc) {
		rc = misc_register(&yudi_fast_device);
		if (rc)
			pr_warn("yudi-dma16: normal fast endpoint unavailable: %d\n", rc);
		else
			yudi_fast_registered = true;
		return 0;
	}
	if (recycle_mib)
		unregister_shrinker(&yudi_recycle_shrinker);
	yudi_cancel_refill();
	cancel_work_sync(&yudi_pressure_work);
free_cache:
	kfree(yudi_recycled_groups);
	return rc;
}

static void __exit yudi_exit(void)
{
	struct page *group;

	if (IS_ENABLED(YUDI_SCANOUT_ONLY)) {
		misc_deregister(&yudi_device);
		cancel_work_sync(&yudi_pressure_work);
		return;
	}
	if (yudi_fast_registered)
		misc_deregister(&yudi_fast_device);
	misc_deregister(&yudi_device);
	if (recycle_mib)
		unregister_shrinker(&yudi_recycle_shrinker);
	yudi_cancel_refill();
	cancel_work_sync(&yudi_pressure_work);
	while ((group = yudi_recycle_pop(NULL)) != NULL)
		__free_pages(group, GROUP_ORDER);
	kfree(yudi_recycled_groups);
}
module_init(yudi_init);
module_exit(yudi_exit);
MODULE_DESCRIPTION("Order-2 DMA-BUF exporter for shared 16 KiB guest page groups");
MODULE_IMPORT_NS(DMA_BUF);
MODULE_LICENSE("GPL");
