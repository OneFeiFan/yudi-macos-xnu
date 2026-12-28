// SPDX-License-Identifier: APSL-2.0
// Experimental REC-only Linux host transport, compiled into split xnu.ko.
// Do not publish user-selected PFNs. Never reuse a framebuffer or GPU loan.
#pragma once
#include <linux/poll.h>
#include <asm/io.h>
#include "audio-state.h"

static bool rec_audio;
module_param(rec_audio, bool, 0400);
static struct ra_state ra_owner;
static void *ra_block;
static bool ra_registered;
static DEFINE_MUTEX(ra_lock);
static DECLARE_WAIT_QUEUE_HEAD(ra_changes);
struct ra_reader { fki_u64 generation; };
static struct ra_reader *ra_current;

static int ra_open(struct inode *inode, struct file *file)
{
    struct ra_reader *r;
    int err = 0;
    if (!uid_eq(current_euid(), GLOBAL_ROOT_UID) || !capable(CAP_SYS_ADMIN))
        return -EPERM;
    r = kzalloc(sizeof(*r), GFP_KERNEL);
    if (!r) return -ENOMEM;
    mutex_lock(&ra_lock);
    if (!ra_live(&ra_owner, ra_owner.area.generation)) err = -ENODEV;
    else if (ra_current) err = -EBUSY;
    else {
        r->generation = ra_owner.area.generation;
        ra_current = r;
        file->private_data = r;
    }
    mutex_unlock(&ra_lock);
    if (err) kfree(r);
    return err;
}

static int ra_close(struct inode *inode, struct file *file)
{
    struct ra_reader *r = file->private_data;
    mutex_lock(&ra_lock);
    if (ra_current == r) ra_current = NULL;
    mutex_unlock(&ra_lock);
    kfree(r);
    return 0;
}

static __poll_t ra_poll(struct file *file, poll_table *pt)
{
    struct ra_reader *r = file->private_data;
    poll_wait(file, &ra_changes, pt);
    return ra_live(&ra_owner, r->generation) ? EPOLLIN | EPOLLRDNORM : EPOLLHUP;
}

static loff_t ra_seek(struct file *file, loff_t offset, int whence)
{
    struct ra_reader *r = file->private_data;
    return fixed_size_llseek(file, offset, whence, ra_live(&ra_owner, r->generation) ? RA_BYTES : 0);
}

static int ra_map(struct file *file, struct vm_area_struct *vma)
{
    struct ra_reader *r = file->private_data;
    unsigned long flags = vma->vm_flags;
    int err = -EINVAL;
    mutex_lock(&ra_lock);
    if (r == ra_current && (flags & VM_READ) &&
        ra_allow_map(&ra_owner, r->generation, vma->vm_end-vma->vm_start, vma->vm_pgoff,
                     !!(flags & VM_SHARED), !!(flags & VM_WRITE), !!(flags & VM_EXEC))) {
        vma->vm_flags &= ~(VM_MAYWRITE | VM_MAYEXEC);
        vma->vm_flags |= VM_DONTEXPAND | VM_DONTDUMP | VM_DONTCOPY;
        err = remap_pfn_range(vma, vma->vm_start, ra_owner.area.pa >> PAGE_SHIFT,
                              RA_BYTES, vma->vm_page_prot);
    }
    mutex_unlock(&ra_lock);
    return err;
}

static const struct file_operations ra_fops = {
    .owner = THIS_MODULE, .open = ra_open, .release = ra_close,
    .poll = ra_poll, .llseek = ra_seek, .mmap = ra_map,
};
static struct miscdevice ra_device = {
    .minor = MISC_DYNAMIC_MINOR, .name = "xnu-shm", .mode = 0600, .fops = &ra_fops,
};

// Called immediately before entering the guest, past the final fallible
// boot step. A disabled or unavailable audio device never aborts the desktop.
static int ra_start(void)
{
    int err;
    BUILD_BUG_ON(PAGE_SIZE != 4096);
    if (!rec_audio) return 0;
    if (ra_block || ra_owner.retired) return -EBUSY;
    ra_block = (void *)__get_free_pages(GFP_KERNEL | __GFP_ZERO | __GFP_NOWARN | __GFP_NORETRY,
                                        get_order(RA_BYTES));
    if (!ra_block) return -ENOMEM;
    if (!ra_reserve(&ra_owner, &guest_ram, virt_to_phys(ra_block), fki_counter())) {
        err = -EINVAL;
        goto fail;
    }
    err = misc_register(&ra_device);
    if (err) goto fail;
    ra_registered = true;
    return 0;
fail:
    ra_retire(&ra_owner, ra_block);
    free_pages((unsigned long)ra_block, get_order(RA_BYTES));
    ra_block = NULL;
    return err;
}

static void ra_withdraw(void)
{
    mutex_lock(&ra_lock);
    if (ra_retire(&ra_owner, ra_block)) wake_up_interruptible(&ra_changes);
    mutex_unlock(&ra_lock);
}

// Module unload is blocked by the file and by the VMA's reference to it.
// Old mappings see only zeros after withdrawal. No new generation is issued
// inside the same module. This avoids a race between unmap and a reader.
static void ra_finish(void)
{
    ra_withdraw();
    if (ra_registered) {
        misc_deregister(&ra_device);
        ra_registered = false;
    }
    if (ra_block) {
        free_pages((unsigned long)ra_block, get_order(RA_BYTES));
        ra_block = NULL;
    }
}
