// SPDX-License-Identifier: GPL-2.0-only
/*
 * The tablet's UART as the controller meets it, for tests/rec_bt_vm. Its rules
 * are those of msm_geni_serial.ko (OS3.0.6.0), uart@894000:
 *   - the port suspends 150 ms after the last byte in either direction
 *     (pm_runtime_set_autosuspend_delay), unless a program holds its clocks
 *     with 0x54ed and until it gives them back with 0x54ee;
 *   - woken by the controller, it drops what came up to the wakeup byte 0xfd
 *     (qcom,wakeup-byte), all of it when there is none.
 * /dev/ttyHSn is the port, /dev/hs-chipn the controller's end of the wire.
 */
#include <linux/kfifo.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/poll.h>
#include <linux/slab.h>
#include <linux/tty.h>
#include <linux/tty_driver.h>
#include <linux/tty_flip.h>

enum { PORTS = 16, IDLE_MS = 150, WAKEUP = 0xfd };

static struct hs {
	struct tty_port port;
	struct miscdevice misc;
	char name[16];
	spinlock_t lock;
	wait_queue_head_t wait;
	DECLARE_KFIFO(tx, u8, 16384);
	unsigned long last;
	int votes;
	u32 baud, dropped;
} *hs;
static struct tty_driver *drv;

static bool asleep(struct hs *h)
{
	return !h->votes && time_after(jiffies, h->last + msecs_to_jiffies(IDLE_MS));
}

static int hs_open(struct tty_struct *t, struct file *f)
{
	struct hs *h = &hs[t->index];

	h->last = jiffies;
	return tty_port_open(&h->port, t, f);
}

static void hs_close(struct tty_struct *t, struct file *f)
{
	struct hs *h = &hs[t->index];

	tty_port_close(&h->port, t, f);
	if (!h->port.count)
		h->votes = 0;	/* "IOCTL vote present. Forcing off" */
}

static void hs_hangup(struct tty_struct *t) { tty_port_hangup(&hs[t->index].port); }

static ssize_t hs_write(struct tty_struct *t, const u8 *b, size_t n)
{
	struct hs *h = &hs[t->index];
	unsigned long flags;

	spin_lock_irqsave(&h->lock, flags);
	h->last = jiffies;	/* sending wakes the port as well */
	n = kfifo_in(&h->tx, b, n);
	spin_unlock_irqrestore(&h->lock, flags);
	wake_up_interruptible(&h->wait);
	return n;
}

static unsigned int hs_room(struct tty_struct *t) { return kfifo_avail(&hs[t->index].tx); }

static int hs_ioctl(struct tty_struct *t, unsigned int cmd, unsigned long arg)
{
	struct hs *h = &hs[t->index];

	switch (cmd) {
	case 0x54ed: h->votes = 1; return 0;
	case 0x54ee: if (!h->votes) return -EPERM; h->votes = 0; h->last = jiffies; return 0;
	case 0x54ef: return !asleep(h);
	}
	return -ENOIOCTLCMD;
}

static void hs_termios(struct tty_struct *t, const struct ktermios *old) { hs[t->index].baud = tty_get_baud_rate(t); }
static int hs_mget(struct tty_struct *t) { return TIOCM_CTS | TIOCM_DSR | TIOCM_CAR; }
static int hs_mset(struct tty_struct *t, unsigned int set, unsigned int clear) { return 0; }

static const struct tty_operations ops = {
	.open = hs_open, .close = hs_close, .hangup = hs_hangup, .write = hs_write, .write_room = hs_room,
	.ioctl = hs_ioctl, .set_termios = hs_termios, .tiocmget = hs_mget, .tiocmset = hs_mset,
};
static const struct tty_port_operations port_ops = {};

static struct hs *of(struct file *f) { return container_of(f->private_data, struct hs, misc); }

static ssize_t chip_read(struct file *f, char __user *to, size_t n, loff_t *off)
{
	struct hs *h = of(f);
	unsigned int got;
	int rc = wait_event_interruptible(h->wait, !kfifo_is_empty(&h->tx));

	if (rc)
		return rc;
	rc = kfifo_to_user(&h->tx, to, n, &got);
	tty_port_tty_wakeup(&h->port);	/* room again */
	return rc ? rc : got;
}

static ssize_t chip_write(struct file *f, const char __user *from, size_t n, loff_t *off)
{
	struct hs *h = of(f);
	size_t at = 0, len = min_t(size_t, n, 8192);
	u8 *b = memdup_user(from, len);

	if (IS_ERR(b))
		return PTR_ERR(b);
	if (asleep(h)) {
		while (at < len && b[at] != WAKEUP)
			at++;
		h->dropped += at;
		at = min(at + 1, len);
	}
	h->last = jiffies;
	if (at < len) {
		tty_insert_flip_string(&h->port, b + at, len - at);
		tty_flip_buffer_push(&h->port);
	}
	kfree(b);
	return len;
}

static __poll_t chip_poll(struct file *f, poll_table *p)
{
	struct hs *h = of(f);

	poll_wait(f, &h->wait, p);
	return EPOLLOUT | (kfifo_is_empty(&h->tx) ? 0 : EPOLLIN | EPOLLRDNORM);
}

/* The rate the port is set to, and how many bytes sleep has cost so far. */
static long chip_ioctl(struct file *f, unsigned int cmd, unsigned long arg)
{
	return cmd == 0x4801 ? of(f)->baud : cmd == 0x4802 ? of(f)->dropped : -ENOTTY;
}

static const struct file_operations chip_ops = {
	.owner = THIS_MODULE, .read = chip_read, .write = chip_write, .poll = chip_poll, .unlocked_ioctl = chip_ioctl,
};

static int __init hs_init(void)
{
	int i, rc;

	hs = kcalloc(PORTS, sizeof(*hs), GFP_KERNEL);
	drv = tty_alloc_driver(PORTS, TTY_DRIVER_REAL_RAW);
	if (!hs || IS_ERR(drv))
		return -ENOMEM;
	drv->driver_name = drv->name = "ttyHS";
	drv->type = TTY_DRIVER_TYPE_SERIAL;
	drv->init_termios = tty_std_termios;
	tty_set_operations(drv, &ops);
	for (i = 0; i < PORTS; i++) {
		tty_port_init(&hs[i].port);
		hs[i].port.ops = &port_ops;
		spin_lock_init(&hs[i].lock);
		init_waitqueue_head(&hs[i].wait);
		INIT_KFIFO(hs[i].tx);
		tty_port_link_device(&hs[i].port, drv, i);
		snprintf(hs[i].name, sizeof(hs[i].name), "hs-chip%d", i);
		hs[i].misc = (struct miscdevice){ .minor = MISC_DYNAMIC_MINOR, .name = hs[i].name, .fops = &chip_ops };
	}
	rc = tty_register_driver(drv);
	for (i = 0; !rc && i < PORTS; i++)
		rc = misc_register(&hs[i].misc);
	return rc;
}
module_init(hs_init);
MODULE_LICENSE("GPL");
