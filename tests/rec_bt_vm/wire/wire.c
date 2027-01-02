// SPDX-License-Identifier: GPL-2.0
// The host's wire of wire-host.h without XNU: what XNU's driver calls is at
// /dev/xnu-guest here. read and write move whole packets, like its thread.
#include <linux/module.h>
#include <linux/slab.h>
struct linux64_buf_req { void *buf; unsigned long len; long result; };
#include "wire-host.h"

static long guest(u32 op, void *data, u32 size, struct wire_call *c)
{
	struct linux64_buf_req q = {c, sizeof(*c), 0};

	*c = (struct wire_call){.abi = WIRE_ABI, .op = op, .data = data, .size = size, .wire = WIRE_BLUETOOTH};
	wire_guest_call(&q);
	return q.result == WIRE_ABI ? c->done : -EIO;
}

static ssize_t g_read(struct file *f, char __user *to, size_t size, loff_t *off)
{
	struct wire_call c;
	u8 *b = kmalloc(4096, GFP_KERNEL);
	long n = guest(WIRE_RECEIVE, b, min_t(size_t, size, 4096), &c);

	if (n > 0 && copy_to_user(to, b, n))
		n = -EFAULT;
	kfree(b);
	return n ? n : c.session ? -EAGAIN : -ENODEV;
}

static ssize_t g_write(struct file *f, const char __user *from, size_t size, loff_t *off)
{
	struct wire_call c;
	u8 *b = memdup_user(from, size);
	long n = guest(WIRE_SEND, b, size, &c);

	kfree(b);
	return n ? n : -EAGAIN;
}

static long g_ioctl(struct file *f, unsigned int cmd, unsigned long arg)
{
	struct wire_call c;

	guest(WIRE_STATUS, NULL, 0, &c);
	return copy_to_user((void __user *)arg, c.address, 6) ? -EFAULT : (long)c.session;
}

static const struct file_operations g_fops = {.owner = THIS_MODULE, .read = g_read, .write = g_write, .unlocked_ioctl = g_ioctl};
static struct miscdevice g_device = {.minor = MISC_DYNAMIC_MINOR, .name = "xnu-guest", .fops = &g_fops};
static int __init wire_init(void) { rec_bt = true; return wire_start() ?: misc_register(&g_device); }
static void __exit wire_exit(void) { misc_deregister(&g_device); wire_finish(); }
module_init(wire_init);
module_exit(wire_exit);
MODULE_LICENSE("GPL");
