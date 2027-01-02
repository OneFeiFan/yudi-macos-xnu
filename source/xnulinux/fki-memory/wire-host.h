// SPDX-License-Identifier: APSL-2.0
// REC's ends of the wires in wire-abi.h: /dev/xnu-bt and /dev/xnu-usb. Each is
// two rings with one writer and one reader, so neither side ever waits for a
// lock of the other: XNU calls from one thread of its driver, REC from the one
// file it may open.
#pragma once
#include <linux/miscdevice.h>
#include <linux/poll.h>
#include <linux/uaccess.h>
#include <linux/vmalloc.h>
#include "wire-abi.h"

#define WIRE_BT_READY _IOW('Y', 0x42, __u8[6]) /* the controller runs, and its address */
struct wire_ring { u32 head, tail; u8 *data; };
struct wire {
	const char *name;
	u32 size;			/* of a ring, a power of two */
	bool *on;
	bool waits;			/* there is nobody before WIRE_BT_READY */
	struct wire_ring in, out;	/* to XNU, from it */
	u32 session, sessions;
	u8 address[6];
	bool registered, ended;
	unsigned long once;
	struct mutex reading, writing;
	wait_queue_head_t wait;
	struct miscdevice device;
};
static bool rec_bt, rec_usb;
module_param(rec_bt, bool, 0400);
module_param(rec_usb, bool, 0400);
static struct wire wires[WIRES] = {
	[WIRE_BLUETOOTH] = {.name = "xnu-bt", .size = 1 << 16, .on = &rec_bt, .waits = true},
	[WIRE_USB] = {.name = "xnu-usb", .size = 1 << 20, .on = &rec_usb},
};

static u32 wire_used(const struct wire_ring *r) { return smp_load_acquire(&r->head) - smp_load_acquire(&r->tail); }

static void wire_store(const struct wire *w, struct wire_ring *r, const u8 *from, u32 n)
{
	u32 at = r->head & (w->size - 1), first = min(n, w->size - at);

	memcpy(r->data + at, from, first);
	memcpy(r->data, from + first, n - first);
	smp_store_release(&r->head, r->head + n);
}

static void wire_fetch(const struct wire *w, struct wire_ring *r, u8 *to, u32 n)
{
	u32 at = r->tail & (w->size - 1), first = min(n, w->size - at);

	memcpy(to, r->data + at, first);
	memcpy(to + first, r->data, n - first);
	smp_store_release(&r->tail, r->tail + n);
}

/* On XNU's processor, inside its call. */
static void wire_guest_call(struct linux64_buf_req *req)
{
	struct wire_call *c = req ? req->buf : NULL;
	struct wire *w;
	u32 n;

	if (!req)
		return;
	req->result = 0;
	if (!c || req->len != sizeof(*c) || c->abi != WIRE_ABI || c->wire >= WIRES || !wires[c->wire].registered)
		return;
	w = &wires[c->wire];
	c->done = 0;
	c->session = smp_load_acquire(&w->session);
	memcpy(c->address, w->address, 6);
	req->result = WIRE_ABI;
	if (!c->session)
		return;
	if (c->op == WIRE_STATUS) {
		c->done = wire_used(&w->in);
		return;
	}
	if (!c->data || !c->size)
		return;
	if (c->op == WIRE_RECEIVE) {
		n = min(c->size, wire_used(&w->in));
		if (!n)
			return;
		wire_fetch(w, &w->in, c->data, n);
	} else if (c->op == WIRE_SEND || c->op == WIRE_SEND_SOME) {
		n = min(c->size, w->size - wire_used(&w->out));
		if (!n || (c->op == WIRE_SEND && n != c->size))
			return;
		wire_store(w, &w->out, c->data, n);
	} else {
		return;
	}
	c->done = n;
	wake_up_interruptible(&w->wait);
}

/* XNU does not look at the rings without a session. */
static void wire_begin(struct wire *w)
{
	w->in.tail = w->in.head;
	w->out.tail = w->out.head;
	if (!++w->sessions)
		++w->sessions;
	smp_store_release(&w->session, w->sessions);
}

static int wire_open(struct inode *inode, struct file *file)
{
	struct wire *w = container_of(file->private_data, struct wire, device);

	if (!capable(CAP_SYS_ADMIN))
		return -EPERM;
	if (READ_ONCE(w->ended))
		return -ENODEV;
	if (test_and_set_bit(0, &w->once))
		return -EBUSY;
	file->private_data = w;
	if (!w->waits)
		wire_begin(w);
	return 0;
}

static int wire_close(struct inode *inode, struct file *file)
{
	struct wire *w = file->private_data;

	smp_store_release(&w->session, 0);
	clear_bit(0, &w->once);
	return 0;
}

static ssize_t wire_read(struct file *file, char __user *to, size_t size, loff_t *off)
{
	struct wire *w = file->private_data;
	u8 piece[256];
	size_t done = 0;
	u32 n;

	mutex_lock(&w->reading);
	while (!wire_used(&w->out)) {
		mutex_unlock(&w->reading);
		if (READ_ONCE(w->ended))
			return 0;
		if (file->f_flags & O_NONBLOCK)
			return -EAGAIN;
		if (wait_event_interruptible(w->wait, wire_used(&w->out) || READ_ONCE(w->ended)))
			return -ERESTARTSYS;
		mutex_lock(&w->reading);
	}
	while (done < size && (n = min3((u32)min_t(size_t, size - done, w->size), wire_used(&w->out), (u32)sizeof(piece)))) {
		wire_fetch(w, &w->out, piece, n);
		if (copy_to_user(to + done, piece, n)) {
			mutex_unlock(&w->reading);
			return -EFAULT;
		}
		done += n;
	}
	mutex_unlock(&w->reading);
	return done;
}

/*
 * Up to a quarter of the ring goes in as a whole, which holds every Bluetooth
 * packet: XNU could start to read half of one and wait. A longer write is a
 * stream's, and takes several.
 */
static ssize_t wire_write(struct file *file, const char __user *from, size_t size, loff_t *off)
{
	struct wire *w = file->private_data;
	u8 *packet;
	int err = 0;

	if (!size)
		return 0;
	size = min_t(size_t, size, w->size / 4);
	packet = vmemdup_user(from, size);
	if (IS_ERR(packet))
		return PTR_ERR(packet);
	mutex_lock(&w->writing);
	while (size > w->size - wire_used(&w->in)) {
		mutex_unlock(&w->writing);
		if (READ_ONCE(w->ended))
			err = -EPIPE;
		else if (file->f_flags & O_NONBLOCK)
			err = -EAGAIN;
		else if (wait_event_interruptible(w->wait, size <= w->size - wire_used(&w->in) || READ_ONCE(w->ended)))
			err = -ERESTARTSYS;
		if (err) {
			kvfree(packet);
			return err;
		}
		mutex_lock(&w->writing);
	}
	wire_store(w, &w->in, packet, size);
	mutex_unlock(&w->writing);
	kvfree(packet);
	return size;
}

static __poll_t wire_poll(struct file *file, poll_table *pt)
{
	struct wire *w = file->private_data;
	__poll_t m = 0;

	poll_wait(file, &w->wait, pt);
	if (READ_ONCE(w->ended))
		return EPOLLHUP | EPOLLIN | EPOLLRDNORM;
	if (wire_used(&w->out))
		m |= EPOLLIN | EPOLLRDNORM;
	if (w->size - wire_used(&w->in) >= w->size / 4)
		m |= EPOLLOUT | EPOLLWRNORM;
	return m;
}

static long wire_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	struct wire *w = file->private_data;
	u8 address[6];

	if (cmd != WIRE_BT_READY || !w->waits)
		return -ENOTTY;
	if (copy_from_user(address, (const void __user *)arg, 6))
		return -EFAULT;
	if (READ_ONCE(w->session))
		return -EALREADY;
	memcpy(w->address, address, 6);
	wire_begin(w);
	return 0;
}

static const struct file_operations wire_fops = {
	.owner = THIS_MODULE, .open = wire_open, .release = wire_close, .read = wire_read, .write = wire_write,
	.poll = wire_poll, .unlocked_ioctl = wire_ioctl, .llseek = no_llseek,
};

/* What is missing here never keeps the desktop from starting. */
static int wire_start(void)
{
	int i, err, first = 0;

	for (i = 0; i < WIRES; i++) {
		struct wire *w = &wires[i];

		if (!*w->on)
			continue;
		mutex_init(&w->reading);
		mutex_init(&w->writing);
		init_waitqueue_head(&w->wait);
		w->in.data = vzalloc(2 * w->size);
		w->out.data = w->in.data + w->size;
		w->device = (struct miscdevice){.minor = MISC_DYNAMIC_MINOR, .name = w->name, .mode = 0600, .fops = &wire_fops};
		err = w->in.data ? misc_register(&w->device) : -ENOMEM;
		if (err) {
			vfree(w->in.data);
			w->in.data = NULL;
			first = first ?: err;
			continue;
		}
		w->registered = true;
	}
	return first;
}

/* After every processor has left XNU. */
static void wire_withdraw(void)
{
	int i;

	for (i = 0; i < WIRES; i++) {
		if (!wires[i].registered)
			continue;
		WRITE_ONCE(wires[i].ended, true);
		smp_store_release(&wires[i].session, 0);
		wake_up_interruptible(&wires[i].wait);
	}
}

static void wire_finish(void)
{
	int i;

	wire_withdraw();
	for (i = 0; i < WIRES; i++) {
		if (!wires[i].registered)
			continue;
		misc_deregister(&wires[i].device);
		wires[i].registered = false;
		vfree(wires[i].in.data);
		wires[i].in.data = NULL;
	}
}
