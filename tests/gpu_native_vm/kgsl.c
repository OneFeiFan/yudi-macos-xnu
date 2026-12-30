// SPDX-License-Identifier: GPL-2.0-only
// A stand-in for KGSL with the ioctls the service uses. Its "GPU" is a kernel
// thread that reads and writes real pages through the addresses it imported:
// it knows the packet that writes a job's number, and copies for the test. What
// it does with an import is what the tablet's msm_kgsl.ko does.
#include <linux/delay.h>
#include <linux/dma-fence.h>
#include <linux/file.h>
#include <linux/sched/mm.h>
#include <linux/highmem.h>
#include <linux/io.h>
#include <linux/kthread.h>
#include <linux/math64.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/slab.h>
#include <linux/sync_file.h>
#include <linux/uaccess.h>
#include <linux/vmalloc.h>
#include "msm_kgsl.h"

#define SVM 0x1000000000ULL
#define SVM_END 0x4000000000ULL
#define CONTEXTS 64
struct object { u32 id; u64 at, flags; long pages; struct list_head node; struct page **page; };
struct job { u32 context, seq, n; struct kgsl_command_object ib[260]; struct list_head node; };
struct note { struct dma_fence f; u32 context, seq; struct list_head node; };

static LIST_HEAD(objects);
static LIST_HEAD(jobs);
static LIST_HEAD(notes);
static DEFINE_MUTEX(tables);
static DEFINE_SPINLOCK(queue);
static DECLARE_WAIT_QUEUE_HEAD(work);
static struct task_struct *gpu;
static struct kgsl_devmemstore *store;
static u32 next_id = 1, queued[CONTEXTS];
static bool used[CONTEXTS], dead[CONTEXTS];
static u32 faults, blind;
static unsigned long long command_ns, start_ns, retire_ns;
module_param(command_ns, ullong, 0400);
module_param(start_ns, ullong, 0400);
module_param(retire_ns, ullong, 0400);
module_param(faults, uint, 0600);
module_param(blind, uint, 0600);	/* a GPU that cannot look into the CPU's caches */

static struct object *find(u32 id)
{
	struct object *o;
	list_for_each_entry(o, &objects, node)
		if (o->id == id)
			return o;
	return NULL;
}
static void destroy(struct object *o)
{
	for (long i = 0; i < o->pages; i++) {
		set_page_dirty_lock(o->page[i]);
		put_page(o->page[i]);
	}
	list_del(&o->node);
	kvfree(o->page);
	kfree(o);
}
/* Under tables. The address of a GPU word, or NULL for a fault. */
static u32 *gpu_word(u64 iova, bool write)
{
	struct object *o;
	list_for_each_entry(o, &objects, node)
		if (iova >= o->at && iova - o->at < (u64)o->pages << PAGE_SHIFT && !(write && o->flags & KGSL_MEMFLAGS_GPUREADONLY))
			return page_address(o->page[(iova - o->at) >> PAGE_SHIFT]) + (iova & ~PAGE_MASK);
	faults++;
	return NULL;
}
static u32 load(u64 iova) { u32 *p = gpu_word(iova, false); return p ? READ_ONCE(*p) : 0; }
static void save(u64 iova, u32 v) { u32 *p = gpu_word(iova, true); if (p) WRITE_ONCE(*p, v); }

static u64 wide(u64 at) { return load(at) | (u64)load(at + 4) << 32; }
/* False: the GPU hangs in it. */
static bool run_ib(const struct kgsl_command_object *ib)
{
	const u64 a = ib->gpuaddr;
	u64 at = a, now;
	if (load(a) == 0xc0de0001) {		/* the test's own copy: from, to, words, add */
		const u32 n = load(a + 20), add = load(a + 24);
		for (u32 i = 0; i < n; i++)
			save(wide(a + 12) + i * 4, load(wide(a + 4) + i * 4) + add);
		return true;
	}
	if (load(a) == 0xc0dedead)
		return false;
	while (at < a + ib->size) {
		const u32 header = load(at), n = header & 0x3fff;
		if (header >> 28 != 7) {
			faults++;
			return true;
		}
		switch (header >> 16 & 0x7f) {
		case 0x46:			/* CP_EVENT_WRITE7: a number, or the counter */
			smp_wmb();
			if (n == 4)
				save(wide(at + 8), load(at + 16));
			else {
				now = mul_u64_u32_div(ktime_get_ns(), 96, 5000);	/* 19.2 MHz */
				save(wide(at + 8), now);
				save(wide(at + 8) + 4, now >> 32);
			}
			break;
		case 0x73:			/* CP_MEM_TO_MEM */
			save(wide(at + 8), load(wide(at + 16)));
			break;
		case 0x3c:			/* CP_WAIT_REG_MEM */
			if (load(wide(at + 8)) != load(at + 16))
				return false;
			break;
		}
		at += 4 + n * 4;
	}
	return true;
}
static void retire(u32 context, u32 seq)
{
	struct note *n, *next;
	unsigned long flags;
	LIST_HEAD(done);
	WRITE_ONCE(store[context].soptimestamp, seq);
	WRITE_ONCE(store[context].eoptimestamp, seq);
	spin_lock_irqsave(&queue, flags);
	list_for_each_entry_safe(n, next, &notes, node)
		if (n->context == context && (s32)(seq - n->seq) >= 0)
			list_move(&n->node, &done);
	spin_unlock_irqrestore(&queue, flags);
	list_for_each_entry_safe(n, next, &done, node) {
		list_del(&n->node);
		local_irq_save(flags);	/* as from the interrupt */
		dma_fence_signal(&n->f);
		local_irq_restore(flags);
		dma_fence_put(&n->f);
	}
}
static int gpu_thread(void *unused)
{
	while (!kthread_should_stop()) {
		struct job *j = NULL;
		bool ok = true;
		wait_event_interruptible(work, !list_empty(&jobs) || kthread_should_stop());
		spin_lock_irq(&queue);
		if (!list_empty(&jobs)) {
			j = list_first_entry(&jobs, struct job, node);
			list_del(&j->node);
		}
		spin_unlock_irq(&queue);
		if (!j)
			continue;
		start_ns = ktime_get_ns();
		WRITE_ONCE(store[0].current_context, j->context);
		mutex_lock(&tables);
		for (u32 i = 0; i < j->n && ok && !dead[j->context]; i++)
			ok = run_ib(&j->ib[i]);
		mutex_unlock(&tables);
		if (!ok) {	/* the recovery: the context dies, and its timestamps say that all is done */
			msleep(20);
			dead[j->context] = true;
			retire(j->context, READ_ONCE(queued[j->context]));
		} else if (!dead[j->context]) {
			retire_ns = ktime_get_ns();
			retire(j->context, j->seq);
		}
		kfree(j);
	}
	return 0;
}

static const char *fence_name(struct dma_fence *f) { return "kgsl-model"; }
static const struct dma_fence_ops fence_ops = { .get_driver_name = fence_name, .get_timeline_name = fence_name };
static DEFINE_SPINLOCK(fence_lock);

static long import(struct kgsl_gpuobj_import *q)
{
	struct kgsl_gpuobj_import_useraddr from;
	struct object *o, *other;
	struct vm_area_struct *vma;
	const u64 bytes = q->priv_len;
	u64 flags = q->flags & 0x19d00ff00ULL;
	long n = bytes >> PAGE_SHIFT, got;

	if (q->type != KGSL_USER_MEM_TYPE_ADDR || copy_from_user(&from, (void __user *)(uintptr_t)q->priv, sizeof(from)))
		return -EINVAL;
	if (!(flags & 1 << 27) || blind)
		flags &= ~(u64)KGSL_MEMFLAGS_IOCOHERENT;
	if (!(flags & KGSL_MEMFLAGS_USE_CPU_MAP) || !bytes || (bytes | from.virtaddr) & ~PAGE_MASK || from.virtaddr < SVM || bytes > SVM_END - from.virtaddr)
		return -EINVAL;
	list_for_each_entry(other, &objects, node)
		if (from.virtaddr < other->at + ((u64)other->pages << PAGE_SHIFT) && other->at < from.virtaddr + bytes)
			return -ENOMEM;
	o = kzalloc(sizeof(*o), GFP_KERNEL);
	o->page = kvmalloc_array(n, sizeof(*o->page), GFP_KERNEL);
	mmap_read_lock(current->mm);
	vma = find_vma(current->mm, from.virtaddr);
	got = vma && vma->vm_start <= from.virtaddr ? get_user_pages(from.virtaddr, n, vma->vm_flags & VM_WRITE ? FOLL_WRITE : 0, o->page) : -EFAULT;
	mmap_read_unlock(current->mm);
	if (got != n) {
		while (got > 0)
			put_page(o->page[--got]);
		kvfree(o->page);
		kfree(o);
		return -EFAULT;
	}
	o->pages = n;
	o->at = from.virtaddr;
	o->flags = flags;
	q->id = o->id = next_id++;
	list_add(&o->node, &objects);
	return 0;
}
static long command(struct kgsl_gpu_command *c)
{
	struct job *j;
	if (c->context_id >= CONTEXTS || !used[c->context_id] || c->numcmds > 260 || !c->numcmds || c->flags != KGSL_CMDBATCH_SUBMIT_IB_LIST || c->cmdsize != sizeof(j->ib[0]))
		return -EINVAL;
	command_ns = ktime_get_ns();
	if (dead[c->context_id])
		return -EDEADLK;
	if ((s32)(c->timestamp - queued[c->context_id]) <= 0)
		return -ERANGE;
	j = kzalloc(sizeof(*j), GFP_KERNEL);
	if (copy_from_user(j->ib, (void __user *)(uintptr_t)c->cmdlist, c->numcmds * sizeof(j->ib[0]))) { kfree(j); return -EFAULT; }
	j->context = c->context_id; j->seq = c->timestamp; j->n = c->numcmds;
	WRITE_ONCE(queued[c->context_id], c->timestamp);
	spin_lock_irq(&queue);
	list_add_tail(&j->node, &jobs);
	spin_unlock_irq(&queue);
	wake_up(&work);
	return 0;
}
static long event(struct kgsl_timestamp_event *e)
{
	struct kgsl_timestamp_event_fence out;
	struct note *n;
	struct sync_file *s;
	bool late;
	if (e->type != KGSL_TIMESTAMP_EVENT_FENCE || e->len != sizeof(out) || e->context_id >= CONTEXTS)
		return -EINVAL;
	n = kzalloc(sizeof(*n), GFP_KERNEL);
	dma_fence_init(&n->f, &fence_ops, &fence_lock, 1, 1);
	n->context = e->context_id; n->seq = e->timestamp;
	s = sync_file_create(&n->f);
	out.fence_fd = get_unused_fd_flags(O_CLOEXEC);
	fd_install(out.fence_fd, s->file);
	spin_lock_irq(&queue);
	late = (s32)(READ_ONCE(store[n->context].eoptimestamp) - n->seq) >= 0;
	if (!late)
		list_add_tail(&n->node, &notes);
	spin_unlock_irq(&queue);
	if (late) { dma_fence_signal(&n->f); dma_fence_put(&n->f); }
	return copy_to_user((void __user *)e->priv, &out, sizeof(out)) ? -EFAULT : 0;
}
static long locked(unsigned int cmd, void *a)
{
	struct object *o;
	u32 id;
	switch (cmd) {
	case IOCTL_KGSL_GPUOBJ_INFO:
		o = find(((struct kgsl_gpuobj_info *)a)->id);
		if (!o)
			return -EINVAL;
		((struct kgsl_gpuobj_info *)a)->gpuaddr = o->at;
		((struct kgsl_gpuobj_info *)a)->flags = o->flags;
		return 0;
	case IOCTL_KGSL_GPUOBJ_IMPORT: return import(a);
	case IOCTL_KGSL_GPUOBJ_FREE:
		o = find(((struct kgsl_gpuobj_free *)a)->id);
		if (!o)
			return -EINVAL;
		destroy(o);
		return 0;
	case IOCTL_KGSL_DRAWCTXT_CREATE:
		for (id = 1; id < CONTEXTS && used[id]; id++) {}
		if (id == CONTEXTS)
			return -ENOSPC;
		used[id] = true; dead[id] = false; queued[id] = 0;
		store[id].eoptimestamp = 0;
		((struct kgsl_drawctxt_create *)a)->drawctxt_id = id;
		return 0;
	case IOCTL_KGSL_CMDSTREAM_READTIMESTAMP_CTXTID: {
		struct kgsl_cmdstream_readtimestamp_ctxtid *q = a;
		if (q->context_id >= CONTEXTS || q->type != KGSL_TIMESTAMP_RETIRED)
			return -EINVAL;
		q->timestamp = READ_ONCE(store[q->context_id].eoptimestamp);
		return 0;
	}
	case IOCTL_KGSL_DRAWCTXT_DESTROY:
		id = ((struct kgsl_drawctxt_destroy *)a)->drawctxt_id;
		dead[id] = true;
		used[id] = false;
		return 0;
	}
	return -ENOTTY;
}
static long kgsl_ioctl(struct file *f, unsigned int cmd, unsigned long arg)
{
	u8 data[128] __aligned(8) = {};
	const u32 n = _IOC_SIZE(cmd);
	long e;
	if (n > sizeof(data) || (_IOC_DIR(cmd) & _IOC_WRITE && copy_from_user(data, (void __user *)arg, n)))
		return -EFAULT;
	if (cmd == IOCTL_KGSL_DEVICE_GETPROPERTY) {
		struct kgsl_device_getproperty *p = (void *)data;
		struct kgsl_devinfo info = { .chip_id = 0x07030002, .gmem_sizebytes = 2 << 20 };
		const u64 wide = 0x4000000;
		const u32 word = p->type == KGSL_PROP_UBWC_MODE ? 4 : 16;
		if (p->type == KGSL_PROP_UCHE_GMEM_VADDR && p->sizebytes == 8)
			return copy_to_user(p->value, &wide, 8) ? -EFAULT : 0;
		if ((p->type == KGSL_PROP_HIGHEST_BANK_BIT || p->type == KGSL_PROP_UBWC_MODE) && p->sizebytes == 4)
			return copy_to_user(p->value, &word, 4) ? -EFAULT : 0;
		return p->type != KGSL_PROP_DEVICE_INFO || p->sizebytes != sizeof(info) || copy_to_user(p->value, &info, sizeof(info)) ? -EINVAL : 0;
	}
	if (cmd == IOCTL_KGSL_GPU_COMMAND)
		e = command((void *)data);
	else if (cmd == IOCTL_KGSL_TIMESTAMP_EVENT)
		e = event((void *)data);
	else {
		mutex_lock(&tables);
		e = locked(cmd, data);
		mutex_unlock(&tables);
	}
	if (!e && _IOC_DIR(cmd) & _IOC_READ && copy_to_user((void __user *)arg, data, n))
		return -EFAULT;
	return e;
}
static int kgsl_release(struct inode *i, struct file *f)	/* what the process left is freed for it */
{
	struct object *o, *next;
	mutex_lock(&tables);
	for (u32 id = 1; id < CONTEXTS; id++) { dead[id] = true; used[id] = false; }
	list_for_each_entry_safe(o, next, &objects, node)
		destroy(o);
	mutex_unlock(&tables);
	return 0;
}
static const struct file_operations fops = { .owner = THIS_MODULE, .unlocked_ioctl = kgsl_ioctl, .release = kgsl_release };
static struct miscdevice kgsl = { .minor = MISC_DYNAMIC_MINOR, .name = "kgsl-3d0", .mode = 0600, .fops = &fops };
static int __init start(void)
{
	store = (void *)get_zeroed_page(GFP_KERNEL);
	gpu = kthread_run(gpu_thread, NULL, "gpu");
	return misc_register(&kgsl);
}
static void __exit end(void)
{
	misc_deregister(&kgsl);
	kthread_stop(gpu);
	free_page((unsigned long)store);
}
module_init(start);
module_exit(end);
MODULE_LICENSE("GPL");
