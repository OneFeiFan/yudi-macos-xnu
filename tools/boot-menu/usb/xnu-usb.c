// SPDX-License-Identifier: GPL-2.0-only
// The device side of AppleUSBVHCI's message protocol (kexts/XnuUsb) for one USB device held through usbfs.
//   xnu-usb SYSFS_NAME [CHANNEL_DEVICE] [-v]   (SYSFS_NAME as in /sys/bus/usb/devices: 1-1)
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/usbdevice_fs.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/uio.h>
#include <time.h>
#include <unistd.h>

enum { MAGIC = 0x5855, K_MSG = 1, K_OUTDATA, K_INWANT, K_INDATA, K_OUTDONE, K_CANCEL, K_HELLO };
struct frame { uint16_t magic; uint8_t kind, queue; uint32_t length; };
struct msg { uint16_t op, status; uint32_t arg; uint64_t payload; };
struct xfer { uint32_t sel, seq, a, b; };
enum { ST_OK = 1, ST_ERR = 2, ST_STALL = 3, ST_ABORT = 4, ST_BADARG = 5, ST_OVERRUN = 6, ST_UNSUP = 9 };
enum { PORT = 1, ADDR = 1, OUT_CAPACITY = 65536 };
enum { P_OVERCURRENT = 1 << 1, P_CONNECTED = 1 << 2, P_RESET = 1 << 3, P_ENABLED = 1 << 4, P_CONNECT_CHANGE = 1 << 18 };

struct ep { int open, type, maxpkt, state, stalled; uint32_t room; };	// by endpoint address
static struct ep eps[256];
struct pend { struct usbdevfs_urb urb; uint32_t sel, seq; int in, ctl, dead, retried, fin; struct pend *next, **prev; };
static struct pend *pending;
static int dev = -1, chan = -1, devnum, verbose;
static const char *name;
static unsigned claimed;
static uint32_t portstatus;
static uint64_t token;
// the control endpoint's request in flight
static struct { int stage; uint8_t setup[8]; uint32_t want_seq, want_len; int have_want, done, status; uint8_t *data; uint32_t len; } ctl;
enum { C_IDLE, C_DATA_OUT, C_RUN };

static void say(const char *f, ...)
{
	struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
	va_list a; va_start(a, f);
	fprintf(stderr, "%5ld.%03ld ", t.tv_sec % 100000, t.tv_nsec / 1000000); vfprintf(stderr, f, a); fputc('\n', stderr);
	va_end(a);
}
static void wr(uint8_t kind, uint8_t queue, const void *a, uint32_t alen, const void *b, uint32_t blen)
{
	struct frame f = { MAGIC, kind, queue, alen + blen };
	struct iovec v[3] = { { &f, sizeof f }, { (void *)a, alen }, { (void *)b, blen } };
	size_t total = sizeof f + alen + blen, done = 0;
	if (chan < 0) return;
	uint8_t *all = malloc(total);
	for (int i = 0; i < 3; i++) { memcpy(all + done, v[i].iov_base, v[i].iov_len); done += v[i].iov_len; }
	for (done = 0; done < total; ) {
		ssize_t n = write(chan, all + done, total - done);
		if (n < 0) { if (errno == EINTR) continue; say("channel write: %s", strerror(errno)); close(chan); chan = -1; break; }
		done += n;
	}
	free(all);
}
static void event(int queue, uint16_t op, uint16_t status, uint32_t arg, uint64_t payload)
{
	struct msg m = { op, status, arg, payload };
	if (verbose || op < 0x1000) say("-> q%d %04x st %u arg %#x payload %#llx", queue, op, status, arg, (unsigned long long)payload);
	wr(K_MSG, queue, &m, sizeof m, 0, 0);
}
static int epq(int ep) { return eps[ep].type == 3 ? 3 : 4; }
static uint32_t sel(int ep) { return ADDR | (uint32_t)ep << 8; }
static void rxd(int ep, uint32_t capacity) { eps[ep].room = capacity; event(epq(ep), 0x1000, 0, sel(ep), capacity); }

static int vstatus(int s)
{
	return s == 0 ? ST_OK : s == -EPIPE ? ST_STALL : s == -EOVERFLOW ? ST_OVERRUN : s == -ENOENT || s == -ECONNRESET ? ST_ABORT : ST_ERR;
}

static void claim_all(void)
{
	for (unsigned i = 0; i < 16; i++) {
		struct usbdevfs_disconnect_claim dc = { .interface = i };
		if (ioctl(dev, USBDEVFS_DISCONNECT_CLAIM, &dc) == 0) claimed |= 1u << i;
		else if (errno != EINVAL && errno != ENOENT) say("claim interface %u: %s", i, strerror(errno));
	}
	say("interfaces claimed 0x%x", claimed);
}
static void release_all(void)
{
	for (unsigned i = 0; i < 16; i++)
		if (claimed & (1u << i) && ioctl(dev, USBDEVFS_RELEASEINTERFACE, &i)) say("release %u: %s", i, strerror(errno));
	claimed = 0;
}
static void discard(int ep)	// ep < 0: all; what was discarded is not reported
{
	for (struct pend *p = pending; p; p = p->next)
		if (ep < 0 || (p->ctl ? 0 : p->urb.endpoint) == ep) { p->dead = 1; ioctl(dev, USBDEVFS_DISCARDURB, &p->urb); }
}
static int submit(int type, uint8_t ep, uint8_t *buf, uint32_t len, int in, uint32_t seq)
{
	struct pend *p = calloc(1, sizeof *p);
	p->sel = sel(type == USBDEVFS_URB_TYPE_CONTROL ? 0 : ep); p->seq = seq; p->in = in; p->ctl = type == USBDEVFS_URB_TYPE_CONTROL;
	p->urb.type = type; p->urb.endpoint = ep; p->urb.buffer = buf; p->urb.buffer_length = len; p->urb.usercontext = p;
	if (ioctl(dev, USBDEVFS_SUBMITURB, &p->urb)) { int e = -errno; free(buf); free(p); return e; }
	p->next = pending; p->prev = &pending; if (pending) pending->prev = &p->next; pending = p;
	return 0;
}

static int sysnum(const char *attr)
{
	char path[128], b[16] = "";
	snprintf(path, sizeof path, "/sys/bus/usb/devices/%s/%s", name, attr);
	int f = open(path, O_RDONLY), n = -1;
	if (f >= 0) { if (read(f, b, sizeof b - 1) > 0 && b[0] >= '0' && b[0] <= '9') n = atoi(b); close(f); }
	return n;
}
static int try_open_dev(void)	// a device other than the last one, on the bus and configured
{
	char path[64];
	if (sysnum("devnum") <= 0 || sysnum("devnum") == devnum || sysnum("bConfigurationValue") <= 0) return 0;
	// the controller is a high-speed one: a SuperSpeed device's descriptors are not valid on it
	if (sysnum("speed") > 480) { devnum = sysnum("devnum"); say("%s is on a %d Mbit/s link: not taken (480 at most)", name, sysnum("speed")); return 0; }
	usleep(300000);	// the host's own drivers bind first; they are then disconnected
	devnum = sysnum("devnum");
	snprintf(path, sizeof path, "/dev/bus/usb/%03d/%03d", sysnum("busnum"), devnum);
	dev = open(path, O_RDWR);
	if (dev < 0) { say("%s: %s", path, strerror(errno)); devnum = 0; return 0; }
	say("device %s", path);
	claim_all();
	return 1;
}

static void port_change(int connected)
{
	portstatus = (connected ? P_CONNECTED : 0) | P_CONNECT_CHANGE;
	event(1, 0x0018, 0, PORT, 0);
}

static void ctl_finish(void)
{
	if (ctl.stage != C_RUN || !ctl.done) return;
	int in = ctl.setup[0] & 0x80, wlen = ctl.setup[6] | ctl.setup[7] << 8;
	if (in && wlen && ctl.status == ST_OK) {
		if (!ctl.have_want) return;	// the host's buffer for the data stage has not come yet
		uint32_t n = ctl.len < ctl.want_len ? ctl.len : ctl.want_len;
		struct xfer x = { sel(0), ctl.want_seq, ST_OK, n };
		wr(K_INDATA, 0, &x, sizeof x, ctl.data, n);
	}
	event(4, 0x1005, ctl.status, sel(0), ctl.len);
	free(ctl.data);
	memset(&ctl, 0, sizeof ctl);
	rxd(0, 8);
}
static void ctl_run(const uint8_t *out, uint32_t outlen)
{
	const uint8_t *s = ctl.setup;
	uint16_t wValue = s[2] | s[3] << 8, wIndex = s[4] | s[5] << 8, wLength = s[6] | s[7] << 8;
	int r = 1;
	ctl.stage = C_RUN;
	if (verbose) say("setup %02x %02x %04x %04x %u", s[0], s[1], wValue, wIndex, wLength);
	if (s[0] == 0x00 && s[1] == 5) r = 0;	// SET_ADDRESS: the host kernel gave the device its address
	else if (s[0] == 0x00 && s[1] == 9) {	// SET_CONFIGURATION: the host kernel has to know
		unsigned v = wValue;
		discard(-1); release_all();
		r = ioctl(dev, USBDEVFS_SETCONFIGURATION, &v) ? -errno : 0;
		say("configuration %u: %d", v, r);
		claim_all();
	} else if (s[0] == 0x01 && s[1] == 11) {	// SET_INTERFACE
		struct usbdevfs_setinterface si = { wIndex, wValue };
		r = ioctl(dev, USBDEVFS_SETINTERFACE, &si) ? -errno : 0;
		say("interface %u alt %u: %d", wIndex, wValue, r);
	} else if (s[0] == 0x02 && s[1] == 1 && wValue == 0) {	// CLEAR_FEATURE(ENDPOINT_HALT)
		unsigned e = wIndex;
		r = ioctl(dev, USBDEVFS_CLEAR_HALT, &e) ? -errno : 0;
	}
	if (r <= 0) { ctl.done = 1; ctl.status = vstatus(r); ctl.len = 0; ctl_finish(); return; }
	uint8_t *b = malloc(8 + wLength);
	memcpy(b, s, 8);
	if (outlen) memcpy(b + 8, out, outlen < wLength ? outlen : wLength);
	r = submit(USBDEVFS_URB_TYPE_CONTROL, 0, b, 8 + wLength, s[0] & 0x80, 0);
	if (r) { ctl.done = 1; ctl.status = vstatus(r); ctl_finish(); }
}

static void reply(const struct msg *m, uint16_t status, uint64_t payload)
{
	struct msg r = { m->op | 0x8000, status, m->arg, payload };
	if (verbose || m->op != 0x0042) say("<- %04x arg %#x payload %#llx : st %u payload %#llx", m->op, m->arg, (unsigned long long)m->payload, status, (unsigned long long)payload);
	wr(K_MSG, 1, &r, sizeof r, 0, 0);
}
static void command(const struct msg *m)
{
	int ep = (m->arg >> 8) & 0xff;
	switch (m->op) {
	case 0x0001: discard(-1); memset(eps, 0, sizeof eps); free(ctl.data); memset(&ctl, 0, sizeof ctl); reply(m, ST_OK, 1u << PORT); break;
	case 0x0002: case 0x0003: case 0x0004: reply(m, ST_OK, 0); break;
	case 0x0005: reply(m, ST_OK, token); break;
	case 0x0010: reply(m, ST_OK, 0); if (dev >= 0) port_change(1); break;
	case 0x0011: case 0x0012: case 0x0013: case 0x0015: reply(m, ST_OK, 0); break;
	case 0x0014: {
		discard(-1);
		release_all();	// a reset with interfaces claimed gives them back to Linux's drivers
		int r = ioctl(dev, USBDEVFS_RESET, 0) ? errno : 0;
		say("port reset: %s", r ? strerror(r) : "done");
		claim_all();
		if (!r) portstatus |= P_ENABLED;
		reply(m, r ? ST_ERR : ST_OK, 0);
		break;
	}
	case 0x0016: portstatus &= ~(uint32_t)(m->payload & 0x560000); reply(m, ST_OK, portstatus); break;
	case 0x0030: reply(m, ST_OK, ADDR); break;
	case 0x0031: discard(-1); memset(eps, 0, sizeof eps); free(ctl.data); memset(&ctl, 0, sizeof ctl); reply(m, ST_OK, 0); break;
	case 0x0040:
		eps[ep] = (struct ep){ .open = 1, .type = (int)(m->payload & 15), .maxpkt = (int)(m->payload >> 16 & 0xffff) };
		say("endpoint %02x type %d maxpacket %d", ep, eps[ep].type, eps[ep].maxpkt);
		reply(m, ST_OK, 0);
		if (!ep) rxd(0, 8);
		else if (!(ep & 0x80)) rxd(ep, OUT_CAPACITY);
		break;
	case 0x0041: discard(ep); eps[ep].open = 0; reply(m, ST_OK, 0); break;
	case 0x0042:
		if (!eps[ep].open) { reply(m, ST_BADARG, 0); break; }
		if (m->payload == 1) { discard(ep); eps[ep].room = 0; if (!ep) { free(ctl.data); memset(&ctl, 0, sizeof ctl); } }
		eps[ep].state = (int)m->payload;
		reply(m, ST_OK, m->payload);
		if (m->payload == 0 && !eps[ep].room) {
			if (!ep) rxd(0, 8);
			else if (!(ep & 0x80)) rxd(ep, OUT_CAPACITY);
		}
		break;
	case 0x0044: { unsigned e = ep; if (ep) ioctl(dev, USBDEVFS_CLEAR_HALT, &e); eps[ep].room = 0; reply(m, ST_OK, 0); break; }
	default:
		if (m->op & 0x4000) { say("abort of %04x", m->op & ~0x4000); break; }
		reply(m, ST_UNSUP, 0);
	}
}

static void take(const struct frame *f, uint8_t *body)
{
	struct xfer x;
	if (f->kind == K_MSG && f->length == sizeof(struct msg)) {
		struct msg m; memcpy(&m, body, sizeof m);
		if (f->queue == 0) command(&m);
		else if (m.op & 0x8000) say("reply %04x st %u on q%u", m.op, m.status, f->queue);
		else if (verbose) say("msg q%u %04x arg %#x payload %#llx", f->queue, m.op, m.arg, (unsigned long long)m.payload);
		return;
	}
	if (f->length < sizeof x) { say("short frame kind %u", f->kind); return; }
	memcpy(&x, body, sizeof x);
	int ep = (x.sel >> 8) & 0xff;
	uint8_t *data = body + sizeof x; uint32_t len = f->length - sizeof x;
	switch (f->kind) {
	case K_OUTDATA: {
		struct xfer d = { x.sel, x.seq, ST_OK, len };
		// the controller keeps what is left of the room while its transfers end on a packet boundary
		if (eps[ep].maxpkt && len % eps[ep].maxpkt == 0 && len < eps[ep].room) eps[ep].room -= len; else eps[ep].room = 0;
		if (!ep) {
			wr(K_OUTDONE, 0, &d, sizeof d, 0, 0);
			if (ctl.stage == C_IDLE && len == 8) {
				memcpy(ctl.setup, data, 8);
				int wlen = data[6] | data[7] << 8;
				if (!(data[0] & 0x80) && wlen) { ctl.stage = C_DATA_OUT; rxd(0, wlen); }
				else ctl_run(0, 0);
			} else if (ctl.stage == C_DATA_OUT) ctl_run(data, len);
			else say("control: %u bytes out in stage %d", len, ctl.stage);
			break;
		}
		uint8_t *b = malloc(len ? len : 1); memcpy(b, data, len);
		int r = submit(eps[ep].type == 3 ? USBDEVFS_URB_TYPE_INTERRUPT : USBDEVFS_URB_TYPE_BULK, ep, b, len, 0, x.seq);
		if (r) { d.a = vstatus(r); d.b = 0; wr(K_OUTDONE, 0, &d, sizeof d, 0, 0); if (!eps[ep].room) rxd(ep, OUT_CAPACITY); }
		break;
	}
	case K_INWANT:
		if (!ep) { ctl.have_want = 1; ctl.want_seq = x.seq; ctl.want_len = x.a; ctl_finish(); break; }
		{
			uint8_t *b = malloc(x.a ? x.a : 1);
			int r = submit(eps[ep].type == 3 ? USBDEVFS_URB_TYPE_INTERRUPT : USBDEVFS_URB_TYPE_BULK, ep, b, x.a, 1, x.seq);
			if (r) { struct xfer d = { x.sel, x.seq, vstatus(r), 0 }; wr(K_INDATA, 0, &d, sizeof d, 0, 0); }
		}
		break;
	case K_CANCEL:
		if (verbose) say("cancel %02x", ep);
		discard(ep);
		if (!ep) { ctl.have_want = 0; }
		break;
	default: say("frame kind %u?", f->kind);
	}
}

static void drop(struct pend *p)
{
	*p->prev = p->next; if (p->next) p->next->prev = p->prev;
	free(p->urb.buffer); free(p);
}
// an endpoint's completions go in the order of its requests: a retried one is behind those submitted after it
static void deliver(int ep)
{
	for (;;) {
		struct pend *o = 0;
		for (struct pend *p = pending; p; p = p->next)
			if (!p->ctl && !p->dead && p->sel == sel(ep) && (!o || (int32_t)(p->seq - o->seq) < 0)) o = p;
		if (!o || !o->fin) return;
		struct usbdevfs_urb *u = &o->urb;
		struct xfer d = { o->sel, o->seq, vstatus(u->status), u->actual_length };
		if (verbose) say("%s %02x done status %d len %d of %d", o->in ? "in" : "out", ep, u->status, u->actual_length, u->buffer_length);
		if (o->in) wr(K_INDATA, 0, &d, sizeof d, u->buffer, u->actual_length);
		else { wr(K_OUTDONE, 0, &d, sizeof d, 0, 0); if (eps[ep].state == 0 && !eps[ep].room) rxd(ep, OUT_CAPACITY); }
		drop(o);
	}
}
static void reap(void)
{
	struct usbdevfs_urb *u;
	while (ioctl(dev, USBDEVFS_REAPURBNDELAY, &u) == 0) {
		struct pend *p = u->usercontext;
		int ep = (p->sel >> 8) & 0xff;
		if (p->ctl) {
			if (ctl.stage == C_RUN && !p->dead) {
				ctl.done = 1; ctl.status = vstatus(u->status); ctl.len = u->actual_length;
				if (p->in && u->actual_length > 0) { ctl.data = malloc(u->actual_length); memcpy(ctl.data, (uint8_t *)u->buffer + 8, u->actual_length); }
				if (verbose) say("control done status %d len %d", u->status, u->actual_length);
				ctl_finish();
			}
		} else if (!p->dead) {
			// AppleUSBVHCI never unhalts a bulk endpoint it saw stall: the halt is cleared here and the transfer ends short;
			// a second stall in a row is retried once
			if (u->status == -EPIPE) {
				unsigned e = ep;
				if (verbose) say("%s %02x stalled, len %d of %d", p->in ? "in" : "out", ep, u->actual_length, u->buffer_length);
				if (ioctl(dev, USBDEVFS_CLEAR_HALT, &e)) say("clear halt %02x: %s", ep, strerror(errno));
				else if (eps[ep].stalled && !p->retried) {
					p->retried = 1;
					if (verbose) say("%02x stalled again: retry", ep);
					if (ioctl(dev, USBDEVFS_SUBMITURB, u) == 0) continue;
					say("resubmit %02x: %s", ep, strerror(errno));
				} else { u->status = 0; eps[ep].stalled = 2; }
			}
			if (eps[ep].stalled) eps[ep].stalled--;
			p->fin = 1;
			deliver(ep);
			continue;
		}
		drop(p);
	}
}
static void gone(void)
{
	say("the device left the bus");
	while (pending) { struct pend *p = pending; pending = p->next; free(p->urb.buffer); free(p); }
	close(dev); dev = -1; claimed = 0;
	port_change(0);
}

int main(int argc, char **argv)
{
	if (argc < 2) { fprintf(stderr, "usage: xnu-usb SYSFS_NAME [CHANNEL_DEVICE] [-v]\n"); return 2; }
	const char *path = argc > 2 && argv[2][0] == '/' ? argv[2] : "/dev/xnu-chan2";
	verbose = !strcmp(argv[argc - 1], "-v");
	signal(SIGPIPE, SIG_IGN);
	name = argv[1];
	token = (uint64_t)time(0) << 20 | (getpid() & 0xfffff);
	while (!try_open_dev()) usleep(50000);
	static uint8_t rx[17 << 20]; size_t have = 0;
	for (;;) {
		if (chan < 0) {
			chan = open(path, O_RDWR);
			if (chan < 0) { usleep(200000); continue; }
			say("%s open", path);
			have = 0; memset(eps, 0, sizeof eps); memset(&ctl, 0, sizeof ctl); discard(-1);
			wr(K_HELLO, 0, 0, 0, 0, 0);
			if (dev >= 0) port_change(1);
			if (chan < 0) { usleep(300000); continue; }	// the other end has not opened again yet
		}
		struct pollfd p[2] = { { chan, POLLIN, 0 }, { dev, POLLOUT, 0 } };
		int n = poll(p, dev >= 0 ? 2 : 1, dev >= 0 ? -1 : 100);
		if (n < 0) { if (errno == EINTR) continue; perror("poll"); return 1; }
		if (dev < 0) { if (try_open_dev()) port_change(1); }
		else {
			if (p[1].revents & POLLOUT) reap();
			if (p[1].revents & (POLLERR | POLLHUP)) { gone(); continue; }
		}
		if (p[0].revents & (POLLIN | POLLHUP)) {
			ssize_t r = read(chan, rx + have, sizeof rx - have);
			if (r <= 0) { say("the channel's other end closed"); close(chan); chan = -1; usleep(300000); continue; }
			have += r;
			size_t at = 0;
			while (have - at >= sizeof(struct frame)) {
				struct frame f; memcpy(&f, rx + at, sizeof f);
				if (f.magic != MAGIC) { say("bad frame"); at = have; break; }
				if (have - at < sizeof f + f.length) break;
				take(&f, rx + at + sizeof f);
				at += sizeof f + f.length;
			}
			memmove(rx, rx + at, have - at); have -= at;
		}
	}
}
