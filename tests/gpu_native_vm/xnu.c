// SPDX-License-Identifier: GPL-2.0-only
// Stands in for xnu.ko next to the real yudi_gpu.ko: guest memory in runs with
// gaps, and a device through which a process plays macOS.
#include <linux/gfp.h>
#include <linux/io.h>
#include <linux/miscdevice.h>
#include <linux/mm.h>
#include <linux/sched.h>
#include <linux/uaccess.h>
#include <linux/wait.h>
#include "gpu-link.h"
#include "guest-ioctl.h"

static struct page *runs[GUEST_RUNS];
static atomic_t pokes;
static u64 bell_ns, poke_ns;
static DECLARE_WAIT_QUEUE_HEAD(poked);

static void *guest_ram(u64 pa, u64 bytes)
{
	for (int i = 0; i < GUEST_RUNS; i++) {
		const u64 start = page_to_phys(runs[i]);
		if (pa >= start && pa - start < GUEST_RUN_BYTES && bytes <= GUEST_RUN_BYTES - (pa - start))
			return page_address(runs[i]) + (pa - start);
	}
	return NULL;
}
static void guest_poke(int cpu) { poke_ns = ktime_get_ns(); atomic_inc(&pokes); wake_up(&poked); }
static const struct yg_guest link = { .owner = THIS_MODULE, .ram = guest_ram, .poke = guest_poke };

static int guest_mmap(struct file *f, struct vm_area_struct *vma)
{
	if (vma->vm_pgoff || vma->vm_end - vma->vm_start != (unsigned long)GUEST_RUNS * GUEST_RUN_BYTES)
		return -EINVAL;
	for (int i = 0; i < GUEST_RUNS; i++) {
		int e = remap_pfn_range(vma, vma->vm_start + (unsigned long)i * GUEST_RUN_BYTES, page_to_pfn(runs[i]), GUEST_RUN_BYTES, vma->vm_page_prot);
		if (e)
			return e;
	}
	return 0;
}

static long guest_ioctl(struct file *f, unsigned int cmd, unsigned long arg)
{
	struct guest_info info = {};
	unsigned long flags;
	u32 seen;
	u64 pa;
	int e;

	switch (cmd) {
	case GUEST_INFO:
		for (int i = 0; i < GUEST_RUNS; i++)
			info.run[i] = page_to_phys(runs[i]);
		info.bell_ns = bell_ns;
		info.poke_ns = poke_ns;
		for (int i = 0; i < GUEST_RUNS; i++)	/* pages somebody else refers to */
			for (int k = 0; k < GUEST_RUN_BYTES >> PAGE_SHIFT; k++)
				info.lent += page_count(runs[i] + k) != 1;
		info.pokes = atomic_read(&pokes);
		return copy_to_user((void __user *)arg, &info, sizeof(info)) ? -EFAULT : 0;
	case GUEST_ATTACH:
	case GUEST_BELL:
		pa = 0;
		if (cmd == GUEST_ATTACH && copy_from_user(&pa, (void __user *)arg, sizeof(pa)))
			return -EFAULT;
		/* as an upcall of the hosted kernel runs */
		preempt_disable();
		local_irq_save(flags);
		e = 0;
		if (cmd == GUEST_ATTACH)
			e = yudi_gpu_attach(pa);
		else {
			bell_ns = ktime_get_ns();
			yudi_gpu_bell(smp_processor_id());
		}
		local_irq_restore(flags);
		preempt_enable();
		return e;
	case GUEST_END:
		return yudi_gpu_end() ? 0 : -EBUSY;
	case GUEST_START:
		return yudi_gpu_start(&link, 0);
	case GUEST_IRQ:
		if (copy_from_user(&seen, (void __user *)arg, sizeof(seen)))
			return -EFAULT;
		if (wait_event_interruptible_timeout(poked, (u32)atomic_read(&pokes) != seen, HZ) < 0)
			return -EINTR;
		seen = atomic_read(&pokes);
		return copy_to_user((void __user *)arg, &seen, sizeof(seen)) ? -EFAULT : 0;
	}
	return -ENOTTY;
}

static const struct file_operations guest_fops = { .owner = THIS_MODULE, .mmap = guest_mmap, .unlocked_ioctl = guest_ioctl };
static struct miscdevice guest_dev = { .minor = MISC_DYNAMIC_MINOR, .name = "guest", .mode = 0600, .fops = &guest_fops };

static void drop(void)
{
	for (int i = 0; i < GUEST_RUNS; i++)
		for (int k = 0; runs[i] && k < GUEST_RUN_BYTES >> PAGE_SHIFT; k++) {
			WARN_ON(page_count(runs[i] + k) != 1);	/* somebody still has it */
			__free_page(runs[i] + k);
		}
}
static int __init start(void)
{
	int e = -ENOMEM;
	for (int i = 0; i < GUEST_RUNS; i++)
		if (!(runs[i] = alloc_pages(GFP_KERNEL | __GFP_ZERO, get_order(GUEST_RUN_BYTES))))
			goto fail;
		else	/* each page counts for itself, as in alloc_contig_pages() memory */
			split_page(runs[i], get_order(GUEST_RUN_BYTES));
	e = yudi_gpu_start(&link, 0);
	if (e)
		goto fail;
	e = misc_register(&guest_dev);
	if (!e)
		return 0;
	yudi_gpu_end();
fail:
	drop();
	return e;
}
static void __exit end(void)
{
	misc_deregister(&guest_dev);
	WARN_ON(!yudi_gpu_end());
	drop();
}
module_init(start);
module_exit(end);
MODULE_LICENSE("GPL");
