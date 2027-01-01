// SPDX-License-Identifier: GPL-2.0-only
// Lends pages of the hosted macOS to KGSL, passes its doorbell on to yudi-gpu
// and interrupts it when a job is done. Loaded before xnu.ko.
#include <linux/dma-fence.h>
#include <linux/file.h>
#include <linux/miscdevice.h>
#include <linux/mm.h>
#include <linux/module.h>
#include <linux/sizes.h>
#include <linux/slab.h>
#include <linux/sync_file.h>
#include <linux/uaccess.h>
#include <linux/version.h>
#include <linux/wait.h>
#include <linux/workqueue.h>
#include "gpu-ioctl.h"
#include "gpu-link.h"
#include "wire.h"

#define YG_REGION PAGE_ALIGN(sizeof(struct yg_shared))
#define YG_SPAN_MAX (1ULL << 30)

#if LINUX_VERSION_CODE >= KERNEL_VERSION(6, 3, 0)
#define yg_flags_set(vma, flags) vm_flags_set(vma, flags)
#else
#define yg_flags_set(vma, flags) ((vma)->vm_flags |= (flags))
#endif

struct yg_watch {
	struct dma_fence_cb cb;
	struct dma_fence *fence;
	struct list_head node;
	bool done;
};

static void yg_reap(struct work_struct *work);
static struct {
	const struct yg_guest *guest;
	u64 region;		/* physical, 0 before the guest gave it */
	int cpu;		/* that rang last, and most likely has the one who waits */
	atomic_t bells, open, loans;	/* loans: mappings of guest pages */
	struct mutex lending;
	struct yg_span *spans;	/* checked, for the next mmap */
	u32 count;
	u64 total;
	wait_queue_head_t wait, idle;
	bool closing;
	spinlock_t lock;
	struct list_head watches;
	struct work_struct reap;
} yg = {
	.wait = __WAIT_QUEUE_HEAD_INITIALIZER(yg.wait),
	.idle = __WAIT_QUEUE_HEAD_INITIALIZER(yg.idle),
	.lock = __SPIN_LOCK_UNLOCKED(yg.lock),
	.watches = LIST_HEAD_INIT(yg.watches),
	.reap = __WORK_INITIALIZER(yg.reap, yg_reap),
	.lending = __MUTEX_INITIALIZER(yg.lending),
};

/* ---- from the guest, with interrupts and preemption off */

static void *yg_ram(u64 pa, u64 bytes) { return yg.guest->ram(pa, bytes); }
static void yg_poke(int cpu) { yg.guest->poke(cpu); }

void yudi_gpu_bell(int cpu)
{
	WRITE_ONCE(yg.cpu, cpu);
	atomic_inc(&yg.bells);
	wake_up_interruptible(&yg.wait);
}
EXPORT_SYMBOL(yudi_gpu_bell);

int yudi_gpu_attach(u64 pa)
{
	if (!pa || pa & ~PAGE_MASK || !yg_ram(pa, YG_REGION))
		return -EINVAL;
	if (READ_ONCE(yg.region) && READ_ONCE(yg.region) != pa)
		return -EBUSY;
	smp_store_release(&yg.region, pa);
	return 0;
}
EXPORT_SYMBOL(yudi_gpu_attach);

/* ---- guest pages in the service, which gives them to KGSL by their address.
 * Each mapping and each user of KGSL's counts as a reference to the page, so
 * none can go to anybody else before all of them let go. */

/* The guest's memory is several allocations that can lie next to each other. A
 * run of pages may span two, each a multiple of 2 MiB. */
static bool yg_owned(const struct yg_span *s)
{
	u64 at = s->physical, left = s->bytes;

	if (!left || (at | left) & ~PAGE_MASK || left > YG_SPAN_MAX || at + left < at)
		return false;
	while (left) {
		const u64 n = min_t(u64, left, SZ_2M - (at & (SZ_2M - 1)));
		if (!yg_ram(at, n))
			return false;
		at += n;
		left -= n;
	}
	return true;
}

static long yg_do_lend(const struct yg_lend __user *arg)
{
	struct yg_lend q;
	struct yg_span *spans;
	u64 total = 0;
	u32 i;

	if (copy_from_user(&q, arg, sizeof(q)))
		return -EFAULT;
	if (!q.count || q.count > YgMaxSpans || q.zero)
		return -EINVAL;
	spans = kvmalloc_array(q.count, sizeof(*spans), GFP_KERNEL);
	if (!spans)
		return -ENOMEM;
	if (copy_from_user(spans, u64_to_user_ptr(q.spans), q.count * sizeof(*spans))) {
		kvfree(spans);
		return -EFAULT;
	}
	for (i = 0; i < q.count; i++) {
		if (!yg_owned(&spans[i])) {
			kvfree(spans);
			return -EINVAL;
		}
		total += spans[i].bytes;
	}
	mutex_lock(&yg.lending);
	swap(yg.spans, spans);
	yg.count = q.count;
	yg.total = total;
	mutex_unlock(&yg.lending);
	kvfree(spans);
	return 0;
}

static void yg_vma_open(struct vm_area_struct *vma) { atomic_inc(&yg.loans); }
static void yg_vma_close(struct vm_area_struct *vma)
{
	if (atomic_dec_and_test(&yg.loans))
		wake_up(&yg.idle);
}
/* Only as a whole: half of it would belong to an object KGSL still has. */
static int yg_vma_split(struct vm_area_struct *vma, unsigned long at) { return -EINVAL; }
static const struct vm_operations_struct yg_vma_ops = {
	.open = yg_vma_open, .close = yg_vma_close,
#if LINUX_VERSION_CODE >= KERNEL_VERSION(5, 11, 0)
	.may_split = yg_vma_split,
#else
	.split = yg_vma_split,
#endif
};

static int yg_map_lent(struct vm_area_struct *vma)
{
	unsigned long at = vma->vm_start;
	u32 i;
	int e = 0;

	mutex_lock(&yg.lending);
	if (!yg.spans || vma->vm_end - vma->vm_start != yg.total) {
		mutex_unlock(&yg.lending);
		return -EINVAL;
	}
	yg_flags_set(vma, VM_DONTCOPY | VM_DONTEXPAND | VM_DONTDUMP);
	for (i = 0; i < yg.count && !e; i++) {
		u64 pa = yg.spans[i].physical, end = pa + yg.spans[i].bytes;
		for (; pa < end && !e; pa += PAGE_SIZE, at += PAGE_SIZE)
			e = vm_insert_page(vma, at, pfn_to_page(PHYS_PFN(pa)));
	}
	kvfree(yg.spans);
	yg.spans = NULL;
	mutex_unlock(&yg.lending);
	if (!e) {
		vma->vm_ops = &yg_vma_ops;
		yg_vma_open(vma);
	}
	return e;
}

/* ---- finished jobs */

static void yg_signaled(struct dma_fence *fence, struct dma_fence_cb *cb)
{
	struct yg_watch *w = container_of(cb, struct yg_watch, cb);

	yg_poke(READ_ONCE(yg.cpu));
	smp_store_release(&w->done, true);
	schedule_work(&yg.reap);	/* the fence cannot go from here */
}

static void yg_reap(struct work_struct *work)
{
	struct yg_watch *w, *next;
	LIST_HEAD(done);

	spin_lock(&yg.lock);
	list_for_each_entry_safe(w, next, &yg.watches, node)
		if (smp_load_acquire(&w->done))
			list_move(&w->node, &done);
	spin_unlock(&yg.lock);
	list_for_each_entry_safe(w, next, &done, node) {
		dma_fence_put(w->fence);
		kfree(w);
	}
}

static long yg_do_watch(int fd)
{
	struct yg_watch *w = kzalloc(sizeof(*w), GFP_KERNEL);
	int e;

	if (!w)
		return -ENOMEM;
	w->fence = sync_file_get_fence(fd);
	if (!w->fence) {
		kfree(w);
		return -EINVAL;
	}
	spin_lock(&yg.lock);
	list_add_tail(&w->node, &yg.watches);
	spin_unlock(&yg.lock);
	e = dma_fence_add_callback(w->fence, &w->cb, yg_signaled);
	if (e) {		/* it was done already */
		yg_poke(READ_ONCE(yg.cpu));
		smp_store_release(&w->done, true);
		schedule_work(&yg.reap);
	}
	return e == -ENOENT ? 0 : e;
}

/* Share a ref, never an fd number, between two unrelated processes.
 * Lookup and replacement serialize. No reference is dropped under a
 * spinlock and KGSL callbacks do not touch this table. */
static DEFINE_MUTEX(panel_files_lock);
static struct yg_panel_file { u32 seq; struct file *file; } panel_files[64];

struct file *yudi_gpu_panel_file(u32 seq)
{
    struct yg_panel_file *p = &panel_files[seq % ARRAY_SIZE(panel_files)];
    struct file *f = NULL;

    mutex_lock(&panel_files_lock);
    /* All jobs here are of the one desktop context, which finishes them in
     * order. After 64 more the entry belongs to a later one, whose fence
     * covers this job as well. An older entry never does. */
    if (seq && p->file && (s32)(p->seq - seq) >= 0)
        f = get_file(p->file);
    mutex_unlock(&panel_files_lock);
    return f;
}
EXPORT_SYMBOL(yudi_gpu_panel_file);

static int yg_panel_watch_job(struct yg_panel_watch *w)
{
    struct yg_panel_file *p = &panel_files[w->seq % ARRAY_SIZE(panel_files)];
    struct file *f, *old;
    int ret;

    if (!w->seq || !(f = fget(w->fd)))
        return -EINVAL;
    ret = yg_do_watch(w->fd);
    if (ret) {
        fput(f);
        return ret;
    }
    mutex_lock(&panel_files_lock);
    old = p->file;
    p->seq = w->seq;
    p->file = f;
    mutex_unlock(&panel_files_lock);
    if (old)
        fput(old);
    return 0;
}

/* ---- the service */

static int yg_dev_open(struct inode *inode, struct file *f)
{
	if (!capable(CAP_SYS_RAWIO))
		return -EPERM;
	if (atomic_cmpxchg(&yg.open, 0, 1))
		return -EBUSY;
	smp_mb();	/* pairs with yudi_gpu_end: it sees this open, or this sees it close */
	if (!READ_ONCE(yg.guest) || READ_ONCE(yg.closing) || !try_module_get(yg.guest->owner)) {
		atomic_set(&yg.open, 0);
		wake_up(&yg.idle);
		return -ENODEV;
	}
	return 0;
}

/* However it ends, macOS must not wait for the service. */
static void yg_lost(void)
{
	const u64 pa = smp_load_acquire(&yg.region);

	if (pa) {
		struct yg_shared *s = yg_ram(pa, YG_REGION);
		smp_store_release(&s->lost, 1);
		yg_poke(READ_ONCE(yg.cpu));
	}
}

static int yg_dev_release(struct inode *inode, struct file *f)
{
	struct yg_watch *w, *next;

    mutex_lock(&panel_files_lock);
    for (unsigned int i = 0; i < ARRAY_SIZE(panel_files); i++) {
        if (panel_files[i].file)
            fput(panel_files[i].file);
        panel_files[i] = (struct yg_panel_file){};
    }
    mutex_unlock(&panel_files_lock);
	/* A callback runs under its fence's lock, which this takes: when it
	 * returns none runs any more. */
	list_for_each_entry(w, &yg.watches, node)
		dma_fence_remove_callback(w->fence, &w->cb);
	cancel_work_sync(&yg.reap);
	list_for_each_entry_safe(w, next, &yg.watches, node) {
		list_del(&w->node);
		dma_fence_put(w->fence);
		kfree(w);
	}
	kvfree(yg.spans);
	yg.spans = NULL;
	yg_lost();
	module_put(yg.guest->owner);
	atomic_set(&yg.open, 0);
	wake_up(&yg.idle);
	return 0;
}

static int yg_dev_mmap(struct file *f, struct vm_area_struct *vma)
{
	const u64 pa = smp_load_acquire(&yg.region);

	if (!pa)
		return -EAGAIN;
	if (!(vma->vm_flags & VM_SHARED))
		return -EINVAL;
	if (vma->vm_pgoff == YG_LENT >> PAGE_SHIFT)
		return yg_map_lent(vma);
	if (vma->vm_pgoff || vma->vm_end - vma->vm_start != YG_REGION)
		return -EINVAL;
	return remap_pfn_range(vma, vma->vm_start, PHYS_PFN(pa), YG_REGION, vma->vm_page_prot);
}

static long yg_dev_ioctl(struct file *f, unsigned int cmd, unsigned long arg)
{
	struct yg_wait q;
	long left;
	int fd;

	switch (cmd) {
	case YG_ATTACHED:
		return smp_load_acquire(&yg.region) ? 0 : -EAGAIN;
	case YG_WAIT:
		if (copy_from_user(&q, (void __user *)arg, sizeof(q)))
			return -EFAULT;
		left = wait_event_interruptible_timeout(yg.wait, (u32)atomic_read(&yg.bells) != q.seen, msecs_to_jiffies(q.timeout_ms));
		if (left < 0)
			return left;
		q.seen = atomic_read(&yg.bells);
		if (copy_to_user((void __user *)arg, &q, sizeof(q)))
			return -EFAULT;
		return left ? 0 : -ETIME;
	case YG_LEND:
		return yg_do_lend((void __user *)arg);
    case YG_PANEL_WATCH: {
        struct yg_panel_watch w;
        if (copy_from_user(&w, (void __user *)arg, sizeof(w)))
            return -EFAULT;
        return yg_panel_watch_job(&w);
    }
	case YG_WATCH:
		if (copy_from_user(&fd, (void __user *)arg, sizeof(fd)))
			return -EFAULT;
		return yg_do_watch(fd);
	case YG_TELL:
		yg_poke(READ_ONCE(yg.cpu));
		return 0;
	}
	return -ENOTTY;
}

static const struct file_operations yg_fops = {
	.owner = THIS_MODULE, .open = yg_dev_open, .release = yg_dev_release,
	.mmap = yg_dev_mmap, .unlocked_ioctl = yg_dev_ioctl, .llseek = noop_llseek,
};
static struct miscdevice yg_dev = { .minor = MISC_DYNAMIC_MINOR, .name = "yudi-gpu", .mode = 0600, .fops = &yg_fops };

int yudi_gpu_start(const struct yg_guest *guest, int cpu)
{
	if (yg.guest)
		return -EBUSY;
	yg.cpu = cpu;
	yg.region = 0;
	yg.closing = false;
	smp_store_release(&yg.guest, guest);
	return 0;
}
EXPORT_SYMBOL(yudi_gpu_start);

bool yudi_gpu_end(void)
{
	if (!yg.guest)
		return true;
	WRITE_ONCE(yg.closing, true);
	smp_mb();
	yg_lost();
	atomic_inc(&yg.bells);
	wake_up_interruptible(&yg.wait);
	if (!wait_event_timeout(yg.idle, !atomic_read(&yg.open) && !atomic_read(&yg.loans), 10 * HZ))
		return false;
	WRITE_ONCE(yg.guest, NULL);
	return true;
}
EXPORT_SYMBOL(yudi_gpu_end);

static int __init yg_init(void) { return misc_register(&yg_dev); }
static void __exit yg_exit(void) { misc_deregister(&yg_dev); }
module_init(yg_init);
module_exit(yg_exit);
MODULE_LICENSE("GPL");
