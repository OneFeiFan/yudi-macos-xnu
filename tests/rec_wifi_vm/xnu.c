// SPDX-License-Identifier: GPL-2.0
// Test double: the real scan-host.h, with the guest's call 832 as a device.
#include <linux/module.h>
#include <linux/miscdevice.h>
#include <linux/fs.h>
#include <linux/uaccess.h>
#include <linux/vmalloc.h>
#include <linux/capability.h>
#include <linux/random.h>
#include <linux/ktime.h>
#include <linux/slab.h>
struct linux64_buf_req { void *buf; unsigned long len; long result; };
static u64 fki_counter(void) { return ktime_get_boottime_ns(); }
static u64 fki_counter_frequency(void) { return NSEC_PER_SEC; }
static void fki_random(void *p, size_t n) { get_random_bytes(p, n); }
#include "scan-host.h"
static ssize_t guest(struct file *f, const char __user *u, size_t n, loff_t *o)
{
    void *b; long r = -EFAULT;
    if (n > sizeof(struct yw_query)) return -EINVAL;
    b = kzalloc(sizeof(struct yw_query), GFP_KERNEL);
    if (!b) return -ENOMEM;
    if (!copy_from_user(b, u, n)) {
        struct linux64_buf_req q = { b, n, 0 };
        yw_host_query(&q);
        r = q.result ? (copy_to_user((void __user *)u, b, n) ? -EFAULT : (long)n) : -ENXIO;
    }
    kfree(b);
    return r;
}
static const struct file_operations gops = { .owner = THIS_MODULE, .write = guest };
static struct miscdevice gdev = { .minor = MISC_DYNAMIC_MINOR, .name = "xnu-guest", .mode = 0600, .fops = &gops };
static int __init xt_up(void) { int e = yw_init(); return e ? e : misc_register(&gdev); }
static void __exit xt_down(void) { misc_deregister(&gdev); yw_release(); }
module_init(xt_up); module_exit(xt_down);
MODULE_LICENSE("GPL");
